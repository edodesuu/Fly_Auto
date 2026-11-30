"""Точка входа: `python -m bot`."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup

from bot.access import AllowListMiddleware
from bot.asm import AsmClient, read_asm_config
from bot.dispatch import plan_for
from bot.driver_handlers import router as driver_router, send_plan
from bot.planner import is_better
from bot.config import Settings, load_settings
from bot.formatting import chunk_lines, group_keyboard, group_text, trip_line
from bot.handlers import COMMANDS, router
from bot.rules import BIG_PAY, is_big, is_good, rank_key
from bot.scanner import Scanner, ScanResult, groups_in_window
from bot.sentry import SentryClient, SessionTakenError
from bot.state import BotState
from bot.timefilter import TimeWindow, by_time, in_window

log = logging.getLogger("bot")

TOP_NEW_LIMIT = 10
DOUBLES_LIMIT = 5


def build_messages(result: ScanResult, window: TimeWindow | None) -> list[tuple[str, InlineKeyboardMarkup | None]]:
    """Сообщения о новом на бирже для чата с окном времени; всё по времени pickup."""
    if result.first_run:
        where = f" (окно ⏰ {window})" if window else ""
        return [(f"🟢 Сканер запущен: на бирже {len(result.upcoming)} предстоящих трипов{where}. "
                 "Дальше присылаю только новые. /top, /big и /doubles — что есть сейчас.", None)]
    messages: list[tuple[str, InlineKeyboardMarkup | None]] = []
    best_doubles = sorted(result.new_doubles, key=lambda d: d.total_pay, reverse=True)
    for d in groups_in_window(best_doubles[:DOUBLES_LIMIT * 4], window)[:DOUBLES_LIMIT]:
        messages.append((group_text(d), group_keyboard(d)))
    fresh = [t for t in result.fresh if in_window(t, window)]
    big = by_time([t for t in fresh if is_big(t)])
    if big:
        header = f"💎 <b>Новые трипы от ${BIG_PAY:.0f}: {len(big)}</b>"
        messages += [(m, None) for m in chunk_lines(header, [trip_line(t) for t in big])]
    good = sorted((t for t in fresh if is_good(t) and not is_big(t)), key=rank_key, reverse=True)
    if good:
        header = f"🆕 <b>Новые хорошие трипы: {len(good)}</b>"
        lines = [trip_line(t) for t in by_time(good[:TOP_NEW_LIMIT])]
        messages += [(m, None) for m in chunk_lines(header, lines)]
    return messages


async def notify(bot: Bot, settings: Settings, state: BotState, result: ScanResult) -> None:
    """Рассылает каждому чату не на паузе новое на бирже в его окне времени."""
    for chat_id in settings.allowed_user_ids - state.paused:
        for text, keyboard in build_messages(result, state.windows.get(chat_id)):
            try:
                await bot.send_message(chat_id, text, reply_markup=keyboard, disable_web_page_preview=True)
            except TelegramAPIError as e:
                # Пользователь ещё не нажал /start или заблокировал бота.
                log.warning("Не отправил в %s: %s", chat_id, e)
                break


async def replan_watches(
    bot: Bot, scanner: Scanner, state: BotState, asm: AsmClient | None, provider_id: int
) -> None:
    """Пересчитывает планы /driver: заменяет, если трип ушёл с биржи или нашёлся вариант лучше."""
    if asm is None or not state.watches:
        return
    drivers = {d.driver_id: d for d in await asm.drivers()}
    available = {t.id for t in scanner.upcoming}
    for watch in list(state.watches.values()):
        driver = drivers.get(watch.driver_id)
        if driver is None:
            continue
        new = await plan_for(driver, watch.window, scanner, asm, provider_id,
                             state.reserved_trip_ids(except_driver=watch.driver_id))
        gone = watch.plan.trip_ids - available
        if gone:
            title = f"♻️ Трипы ушли с биржи ({len(gone)}), новый план"
        elif is_better(new, watch.plan):
            title = f"♻️ Замена лучше: ${watch.plan.pay:.2f} → ${new.pay:.2f}"
        else:
            continue
        watch.plan = new
        await send_plan(bot, driver, watch, title)


async def scan_loop(
    bot: Bot, settings: Settings, scanner: Scanner, state: BotState, asm: AsmClient | None
) -> None:
    while True:
        try:
            result = await scanner.scan()
            state.last_error = None
            log.info("Скан: на бирже %d, новых %d, даблов %d",
                     result.total, len(result.fresh), len(result.new_doubles))
            await notify(bot, settings, state, result)
            await replan_watches(bot, scanner, state, asm, settings.sentry_provider_id)
        except SessionTakenError as e:
            state.last_error = str(e)
            log.warning("Sentry: %s", e)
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
    asm = AsmClient(read_asm_config(), settings.asm_db_password) if settings.asm_db_password else None
    if asm is None:
        log.warning("ASM_DB_PASSWORD не задан: /driver отключён")
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(scanner=scanner, bot_state=state, asm=asm, provider_id=settings.sentry_provider_id)
    dp.message.outer_middleware(AllowListMiddleware(settings.allowed_user_ids))
    dp.include_router(router)
    dp.include_router(driver_router)
    await bot.set_my_commands(COMMANDS)
    loop_task = asyncio.create_task(scan_loop(bot, settings, scanner, state, asm))
    try:
        await dp.start_polling(bot)
    finally:
        loop_task.cancel()
        await client.close()
        if asm is not None:
            asm.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
