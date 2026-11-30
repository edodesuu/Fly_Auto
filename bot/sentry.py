"""Клиент недокументированного REST API nemt.sentryms.com."""

import logging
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


class SentryError(Exception):
    """Ошибка обращения к sentry."""


class UnauthorizedError(SentryError):
    """Токен сессии отклонён (401)."""


class SentryClient:
    """Ходит в sentry; при 401 сам перелогинивается, если заданы логин и пароль."""

    def __init__(self, login: str | None, password: str | None, token: str | None) -> None:
        self._login = login
        self._password = password
        self._token = token
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120))

    async def close(self) -> None:
        await self._session.close()

    async def login(self) -> None:
        """csrf-token → start-session; токен приходит в cookie."""
        if not (self._login and self._password):
            raise UnauthorizedError("нет SENTRY_LOGIN/SENTRY_PASSWORD для входа")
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
                    raise SentryError(f"вход не удался: {r.status} {(await r.text())[:200]}")
                cookie = r.cookies.get(TOKEN_COOKIE)
        if cookie is None:
            raise SentryError(f"sentry не выдал cookie {TOKEN_COOKIE}")
        self._token = unquote(cookie.value)
        log.info("Вошёл в sentry, получен новый токен")

    async def _get_json(self, path: str, params: dict[str, str]) -> Any:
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
                if r.status == 401:
                    if attempt == 0 and self._password:
                        await self.login()
                        continue
                    raise UnauthorizedError("sentry: 401 — токен устарел")
                if r.status != 200:
                    raise SentryError(f"sentry ответил {r.status} {r.reason}")
                return await r.json(content_type=None)
        raise UnauthorizedError("sentry: 401 после перелогина")

    async def fetch_marketplace(self, date_min: str, date_max: str) -> list[Trip]:
        """Все свободные трипы биржи за даты (включительно)."""
        trips: list[Trip] = []
        page = 1
        while True:
            # sort без «+»: закодированный %2B сервер отвергает с 400.
            body = await self._get_json("/rest/marketplace/trips.json", {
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
