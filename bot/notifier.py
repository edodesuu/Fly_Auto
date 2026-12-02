"""Фоновые уведомления: новое на бирже, пересчёт /driver, отмены трипов в ASM."""

import logging
from collections.abc import Callable
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup

from bot.asm import Assignment, AsmClient
from bot.dispatch import now_ny, plan_for
from bot.driver_handlers import send_plan
from bot.formatting import chunk_lines, group_keyboard, group_text, trip_line
from bot.planner import is_better
from bot.rules import BIG_PAY, group_per_hour, is_big, is_good, is_good_group, rank_key
from bot.scanner import Scanner, ScanResult, groups_in_window
from bot.state import BotState
from bot.timefilter import TimeWindow, by_time, in_window

log = logging.getLogger(__name__)

TOP_NEW_LIMIT = 10
GROUPS_LIMIT = 5

Message = tuple[str, InlineKeyboardMarkup | None]


def build_messages(result: ScanResult, window: TimeWindow | None, with_good: bool) -> list[Message]:
    """Сообщения о новом на бирже для чата: триплы/мульти, от $50 и (по /alerts) хорошие; по времени pickup."""
    if result.first_run:
        where = f" (окно ⏰ {window})" if window else ""
        return [(f"🟢 Сканер запущен: на бирже {len(result.upcoming)} предстоящих трипов{where}. "
                 "Дальше присылаю только новые. /top, /big, /triples и /multi — что есть сейчас.", None)]
    messages: list[Message] = []
    good_groups = [g for g in result.new_groups if is_good_group(g)]
    best_groups = sorted(good_groups, key=group_per_hour, reverse=True)
    for g in groups_in_window(best_groups[:GROUPS_LIMIT * 4], window)[:GROUPS_LIMIT]:
        messages.append((group_text(g), group_keyboard(g)))
    fresh = [t for t in result.fresh if in_window(t, window)]
    big = by_time([t for t in fresh if is_big(t)])
    if big:
        header = f"💎 <b>Новые трипы от ${BIG_PAY:.0f}: {len(big)}</b>"
        messages += [(m, None) for m in chunk_lines(header, [trip_line(t) for t in big])]
    good = sorted((t for t in fresh if is_good(t) and not is_big(t)), key=rank_key, reverse=True)
    if with_good and good:
        header = f"🆕 <b>Новые хорошие трипы: {len(good)}</b>"
        lines = [trip_line(t) for t in by_time(good[:TOP_NEW_LIMIT])]
        messages += [(m, None) for m in chunk_lines(header, lines)]
    return messages


async def broadcast(bot: Bot, chats: set[int], messages_for: Callable[[int], list[Message]]) -> None:
    """Шлёт каждому чату его сообщения; чат, куда отправить нельзя, пропускает."""
    for chat_id in chats:
        for text, keyboard in messages_for(chat_id):
            try:
                await bot.send_message(chat_id, text, reply_markup=keyboard, disable_web_page_preview=True)
            except TelegramAPIError as e:
                # Пользователь ещё не нажал /start или заблокировал бота.
                log.warning("Не отправил в %s: %s", chat_id, e)
                break


async def notify_market(bot: Bot, chats: set[int], state: BotState, result: ScanResult) -> None:
    await broadcast(bot, chats - state.paused, lambda chat_id: build_messages(
        result, state.windows.get(chat_id), chat_id in state.good_alerts))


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


def new_cancellations(previous: dict[str, bool] | None, current: list[Assignment]) -> list[Assignment]:
    """Назначения, которые стали отменёнными с прошлой проверки; первая проверка — тихая."""
    if previous is None:
        return []
    return [a for a in current if a.canceled and previous.get(a.trip_id) is False]


async def watch_cancellations(bot: Bot, chats: set[int], state: BotState, asm: AsmClient | None) -> None:
    """Сообщает об отменах назначенных трипов в ASM (кэш ASM — раз в минуту)."""
    if asm is None:
        return
    current = await asm.assignments(now_ny().date())
    canceled = new_cancellations(state.cancel_snapshot, current)
    state.cancel_snapshot = {a.trip_id: a.canceled for a in current}
    if not canceled:
        return
    names = {d.driver_id: d.name for d in await asm.drivers()}
    lines = [
        f"❌ {escape(a.trip_id)} — {escape(names.get(a.driver_id, a.driver_id))} "
        f"(статус {escape(a.route_status)}, ${a.cost:.2f})"
        for a in canceled
    ]
    messages = [(m, None) for m in chunk_lines(f"🚫 <b>Отменены в ASM: {len(canceled)}</b>", lines)]
    await broadcast(bot, chats - state.paused, lambda _chat: messages)
