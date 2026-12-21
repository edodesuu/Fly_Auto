"""Клиент недокументированного REST API nemt.sentryms.com."""

import json
import logging
import time
from typing import Any
from urllib.parse import unquote

import aiohttp

from bot.models import Trip, parse_trip

log = logging.getLogger(__name__)

ORIGIN = "https://nemt.sentryms.com"
TOKEN_COOKIE = "Ambulette-Rest-Authorization"
# Сервер отдаёт ~700 трипов за ~30 с; одна большая страница быстрее пагинации.
PAGE_SIZE = 1000
EXPAND = ",".join([
    "leg.service_level",
    "leg.trip_reason",
    "leg.pick_up.location.county",
    "leg.pick_up.location.time_zone",
    "leg.drop_off.location.county",
    "leg.drop_off.location.time_zone",
])


# sentry допускает одну сессию на аккаунт; чаще перезаходить — выбивать браузер диспетчера.
RELOGIN_COOLDOWN_SECONDS = 120
# После captcha sentry не пустит логином/паролем; частые попытки только продлевают блок.
CAPTCHA_PAUSE_SECONDS = 15 * 60
AUTH_STATUSES = frozenset({401, 403, 419, 440})


def _is_session_lost(status: int, body: str) -> bool:
    """Признаки истёкшей сессии: статус авторизации или «expired» в ответе."""
    if status in AUTH_STATUSES:
        return True
    head = body[:500].lstrip()
    if head.startswith("["):  # обычный список трипов
        return False
    lowered = head.lower()
    return "expired" in lowered or "unauthorized" in lowered or "<html" in lowered


OWN_TRIPS_PATH = "/rest/view/transportation_provider_trips_data_active.json"
OWN_EXPAND = ",".join([
    "leg.service_level",
    "leg.pick_up.location.county",
    "leg.drop_off.location.county",
])


class SentryError(Exception):
    """Ошибка обращения к sentry."""


class UnauthorizedError(SentryError):
    """Токен сессии отклонён (401)."""


class CaptchaRequiredError(SentryError):
    """sentry требует captcha при входе — нужен токен из браузера (/token)."""


class SessionTakenError(UnauthorizedError):
    """Сессию выбил вход тем же логином в другом месте (браузер диспетчера)."""


class SentryClient:
    """Ходит в sentry; при 401 сам перелогинивается, если заданы логин и пароль."""

    def __init__(self, login: str | None, password: str | None, token: str | None) -> None:
        self._login = login
        self._password = password
        self._token = token
        self.allow_login = lambda: True
        self._last_login = 0.0
        self._captcha_until = 0.0
        # Без cookie: старый PHPSESSID из прошлой сессии ломает запросы с новым токеном.
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=120), cookie_jar=aiohttp.DummyCookieJar()
        )

    async def close(self) -> None:
        await self._session.close()

    async def login(self) -> None:
        """csrf-token → start-session; токен приходит в cookie."""
        if not self.allow_login():
            raise UnauthorizedError("Для /big нужна общая сессия Firefox: установи SENTRY_AUTH или используй /token")
        if not (self._login and self._password):
            raise UnauthorizedError("нет SENTRY_LOGIN/SENTRY_PASSWORD для входа")
        if time.monotonic() < self._captcha_until:
            left = (self._captcha_until - time.monotonic()) / 60
            raise CaptchaRequiredError(f"sentry требует captcha; следующая попытка входа через {left:.0f} мин "
                                       "или пришли токен из браузера: /token")
        jar = aiohttp.CookieJar()
        async with aiohttp.ClientSession(cookie_jar=jar, timeout=self._session.timeout) as s:
            async with s.get(f"{ORIGIN}/auth/csrf-token") as r:
                r.raise_for_status()
            async with s.post(
                f"{ORIGIN}/auth/start-session",
                json={"username": self._login, "password": self._password},
                headers={"X-Requested-With": "XMLHttpRequest"},
            ) as r:
                if r.status != 200:
                    text = await r.text()
                    if "captcha_required" in text:
                        self._captcha_until = time.monotonic() + CAPTCHA_PAUSE_SECONDS
                        raise CaptchaRequiredError(
                            "sentry требует captcha при входе: войди в sentry в браузере и пришли токен "
                            f"/token (cookie {TOKEN_COOKIE}); сам пробую снова через "
                            f"{CAPTCHA_PAUSE_SECONDS // 60} мин")
                    raise SentryError(f"вход не удался: {r.status} {text[:200]}")
                cookie = r.cookies.get(TOKEN_COOKIE)
        if cookie is None:
            raise SentryError(f"sentry не выдал cookie {TOKEN_COOKIE}")
        self._token = unquote(cookie.value)
        self._last_login = time.monotonic()
        log.info("Вошёл в sentry, получен новый токен")

    def set_token(self, token: str) -> None:
        """Токен сессии, полученный вручную из браузера (обход входа с captcha)."""
        self._token = unquote(token.strip())
        self._last_login = time.monotonic()
        self._captcha_until = 0.0

    async def get_json(self, path: str, params: dict[str, str]) -> Any:
        if self._token is None:
            await self.login()
        for attempt in range(2):
            async with self._session.get(
                ORIGIN + path,
                params=params,
                headers={
                    "Authorization": f"Basic {self._token}",
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
            ) as r:
                text = await r.text()
                if _is_session_lost(r.status, text):
                    # Следующий скан начнётся с нового входа, даже если перелогин сейчас не удался.
                    self._token = None
                    since_login = time.monotonic() - self._last_login
                    if since_login < RELOGIN_COOLDOWN_SECONDS:
                        # sentry держит одну сессию на аккаунт: кто-то вошёл тем же логином.
                        # Сразу не перезаходим, чтобы не выбивать диспетчера по кругу.
                        raise SessionTakenError(
                            f"сессию перехватил другой вход тем же логином через {since_login:.0f} с; "
                            f"перезайду не раньше чем через {RELOGIN_COOLDOWN_SECONDS} с после входа"
                        )
                    if attempt == 0 and self._password:
                        log.warning("Сессия sentry истекла (%s), перезахожу", r.status)
                        await self.login()
                        continue
                    raise UnauthorizedError(f"sentry: сессия истекла ({r.status})")
                if r.status != 200:
                    raise SentryError(f"sentry ответил {r.status} {r.reason}")
                return json.loads(text)
        raise UnauthorizedError("sentry: сессия истекла и после перезахода")

    async def fetch_marketplace(self, date_min: str, date_max: str) -> list[Trip]:
        """Все свободные трипы биржи за даты (включительно)."""
        trips: list[Trip] = []
        page = 1
        while True:
            # sort без «+»: закодированный %2B сервер отвергает с 400.
            body = await self.get_json("/rest/marketplace/trips.json", {
                "expand": EXPAND,
                "page_size": str(PAGE_SIZE),
                "page_count": "1",
                "page": str(page),
                "date_min": date_min,
                "date_max": date_max,
                "sort": "scheduled_pick_up_timestamp",
            })
            if not isinstance(body, list):
                raise SentryError("sentry вернул не массив трипов")
            trips.extend(parse_trip(x) for x in body)
            if len(body) < PAGE_SIZE:
                return trips
            page += 1

    async def fetch_own_trips(self, provider_id: int, date_min: str, date_max: str) -> list[Trip]:
        """Трипы, уже взятые компанией (одна страница до PAGE_SIZE): плановые PU/DO и координаты."""
        # sort без «+»: закодированный %2B сервер отвергает с 400.
        body = await self.get_json(OWN_TRIPS_PATH, {
            "expand": OWN_EXPAND,
            "page_size": str(PAGE_SIZE),
            "page_count": "1",
            "page": "1",
            "date_min": date_min,
            "date_max": date_max,
            "transportation_provider.id": str(provider_id),
            "sort": "scheduled_pick_up_timestamp",
        })
        if not isinstance(body, list):
            raise SentryError("sentry вернул не массив трипов компании")
        return [parse_trip(x) for x in body]
