"""Точка входа: `python -m bot`."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError

from bot.access import AllowListMiddleware
from bot.config import Settings, load_settings
from bot.formatting import chunk_lines, double_keyboard, double_text, trip_line
from bot.handlers import router
from bot.scanner import Scanner, ScanResult
from bot.sentry import SentryClient
from bot.state import BotState

log = logging.getLogger("bot")

TOP_NEW_LIMIT = 10
DOUBLES_LIMIT = 5


async def notify(bot: Bot, settings: Settings, state: BotState, result: ScanResult) -> None:
    """Рассылает новые дабл трипы и топ новых трипов всем, кто не на паузе."""
    if result.first_run:
        messages = [(f"🟢 Сканер запущен: на бирже {len(result.upcoming)} предстоящих трипов. "
                     "Дальше присылаю только новые. /top и /doubles — что есть сейчас.", None)]
    else:
        messages = [(double_text(d), double_keyboard(d)) for d in result.new_doubles[:DOUBLES_LIMIT]]
        if result.fresh:
            best = sorted(result.fresh, key=lambda t: t.pay_per_mile, reverse=True)[:TOP_NEW_LIMIT]
            header = f"🆕 <b>Новых трипов: {len(result.fresh)}</b>, лучшие по $/миле:"
            messages += [(m, None) for m in chunk_lines(header, [trip_line(t) for t in best])]

    for chat_id in settings.allowed_user_ids - state.paused:
        for text, keyboard in messages:
            try:
                await bot.send_message(chat_id, text, reply_markup=keyboard, disable_web_page_preview=True)
            except TelegramAPIError as e:
                # Пользователь ещё не нажал /start или заблокировал бота.
                log.warning("Не отправил в %s: %s", chat_id, e)
                break


async def scan_loop(bot: Bot, settings: Settings, scanner: Scanner, state: BotState) -> None:
    while True:
        try:
            result = await scanner.scan()
            state.last_error = None
            log.info("Скан: на бирже %d, новых %d, даблов %d",
                     result.total, len(result.fresh), len(result.new_doubles))
            await notify(bot, settings, state, result)
        except Exception as e:  # noqa: BLE001 — цикл не должен падать от сбоя сети/sentry
            state.last_error = str(e)
            log.exception("Ошибка скана")
        await asyncio.sleep(settings.poll_seconds)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.allowed_user_ids:
        log.warning("ALLOWED_USER_IDS пуст: бот никого не пустит и никому не пришлёт уведомления")
    client = SentryClient(settings.sentry_login, settings.sentry_password, settings.sentry_auth)
    scanner = Scanner(client)
    state = BotState()
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(scanner=scanner, state=state)
    dp.message.outer_middleware(AllowListMiddleware(settings.allowed_user_ids))
    dp.include_router(router)
    loop_task = asyncio.create_task(scan_loop(bot, settings, scanner, state))
    try:
        await dp.start_polling(bot)
    finally:
        loop_task.cancel()
        await client.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
