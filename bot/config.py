"""Настройки бота из .env."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    allowed_user_ids: frozenset[int]
    sentry_login: str | None
    sentry_password: str | None
    sentry_auth: str | None
    poll_seconds: int
    asm_db_password: str | None
    sentry_provider_id: int  # transportation_provider.id компании в sentry
    triplink_login: str | None
    triplink_password: str | None
    triplink_token: str | None  # JWT из браузера, если вход паролем не проходит


def load_settings() -> Settings:
    """Читает .env и окружение; падает с понятной ошибкой, если нет обязательного."""
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Нет BOT_TOKEN в .env")
    ids = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
    return Settings(
        bot_token=token,
        allowed_user_ids=frozenset(ids),
        sentry_login=os.getenv("SENTRY_LOGIN") or None,
        sentry_password=os.getenv("SENTRY_PASSWORD") or None,
        sentry_auth=os.getenv("SENTRY_AUTH") or None,
        poll_seconds=int(os.getenv("POLL_SECONDS", "20")),
        asm_db_password=os.getenv("ASM_DB_PASSWORD") or None,
        sentry_provider_id=int(os.getenv("SENTRY_PROVIDER_ID", "1150")),
        triplink_login=os.getenv("TRIPAI_LOGIN") or None,
        triplink_password=os.getenv("TRIPAI_PASSWD") or None,
        triplink_token=os.getenv("TRIPAI_TOKEN") or None,
    )
