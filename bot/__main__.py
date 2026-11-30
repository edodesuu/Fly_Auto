"""Точка входа: `python -m bot`."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup

from bot.access import AllowListMiddleware
from bot.config import Settings, load_settings
from bot.formatting import chunk_lines, double_keyboard, double_text, trip_line
from bot.handlers import router
from bot.rules import BIG_PAY, is_big, is_good, rank_key
from bot.scanner import Scanner, ScanResult
from bot.sentry import SentryClient
from bot.state import BotState

log = logging.getLogger("bot")

TOP_NEW_LIMIT = 10
DOUBLES_LIMIT = 5


async def notify(bot: Bot, settings: Settings, state: BotState, result: ScanResult) -> None:
    """Рассылает новые дабл трипы, трипы от $50 и хорошие новые трипы всем, кто не на паузе."""
    messages: list[tuple[str, InlineKeyboardMarkup | None]]
    if result.first_run:
        messages = [(f"🟢 Сканер запущен: на бирже {len(result.upcoming)} предстоящих трипов. "
                     "Дальше присылаю только новые. /top, /big и /doubles — что есть сейчас.", None)]
    else:
        messages = [(double_text(d), double_keyboard(d)) for d in result.new_doubles[:DOUBLES_LIMIT]]
        big = sorted((t for t in result.fresh if is_big(t)), key=lambda t: t.pay, reverse=True)
        if big:
            header = f"💎 <b>Новые трипы от ${BIG_PAY:.0f}: {len(big)}</b>"
            messages += [(m, None) for m in chunk_lines(header, [trip_line(t) for t in big])]
        good = sorted((t for t in result.fresh if is_good(t) and not is_big(t)), key=rank_key, reverse=True)
        if good:
            header = f"🆕 <b>Новые хорошие трипы: {len(good)}</b>"
            messages += [(m, None) for m in chunk_lines(header, [trip_line(t) for t in good[:TOP_NEW_LIMIT]])]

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
