"""Доступ только для пользователей из ALLOWED_USER_IDS: в трипах данные пациентов."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject


class AllowListMiddleware(BaseMiddleware):
    def __init__(self, allowed: frozenset[int]) -> None:
        self._allowed = allowed

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, CallbackQuery) and event.from_user.id not in self._allowed:
            await event.answer("Нет доступа.", show_alert=True)
            return None
        if isinstance(event, Message) and event.from_user:
            if event.from_user.id not in self._allowed:
                await event.answer(
                    f"Нет доступа. Твой ID: <code>{event.from_user.id}</code> — "
                    "добавь его в ALLOWED_USER_IDS в .env и перезапусти бота."
                )
                return None
        return await handler(event, data)
