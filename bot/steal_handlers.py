"""Команда /steal и фоновая проверка забранных трипов triplink."""

import logging
import re

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from bot.dispatch import now_ny
from bot.formatting import chunk_lines
from bot.state import BotState
from bot.steal import StealWatch, available_in, steal_window, taken, trip_card
from bot.triplink import TriplinkClient, TriplinkError, TriplinkTrip

log = logging.getLogger(__name__)
router = Router()

_START_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?$")
STEAL_HELP = (
    "Формат: /steal [время]\n"
    "/steal — свободные трипы triplink с pickup от «сейчас» (NY) до +1 ч\n"
    "/steal 6 · /steal 14:30 — с этого времени сегодня на час · /steal off — перестать следить"
)


def _start(args: str) -> str | None:
    m = _START_RE.match(args)
    if not m or int(m[1]) > 23 or int(m[2] or 0) > 59:
        return None
    return f"{int(m[1]):02d}:{m[2] or '00'}"


@router.message(Command("steal"))
async def steal(message: Message, command: CommandObject, bot_state: BotState,
                triplink: TriplinkClient | None) -> None:
    args = (command.args or "").strip().lower()
    if args in ("off", "выкл"):
        bot_state.steal_watches.pop(message.chat.id, None)
        await message.answer("🕵️ Слежение /steal снято.")
        return
    start_hhmm = _start(args) if args else None
    if args and start_hhmm is None:
        await message.answer(STEAL_HELP)
        return
    if triplink is None:
        await message.answer("triplink не настроен: нужны TRIPAI_LOGIN и TRIPAI_PASSWD в .env")
        return
    start, end = steal_window(now_ny(), start_hhmm)
    try:
        trips = available_in(await triplink.trips(start[:10], end), start, end)
        await triplink.fill_details(trips)
    except TriplinkError as e:
        await message.answer(f"⚠️ triplink: {e}")
        return
    bot_state.steal_watches[message.chat.id] = StealWatch(
        message.chat.id, start, end, {t.trip_id: t for t in trips})
    title = f"🕵️ <b>triplink {start[11:16]}–{end[11:16]}: свободных {len(trips)}</b>"
    if not trips:
        await message.answer(f"{title}\nСвободных трипов нет.")
        return
    for text in chunk_lines(title, ["\n" + trip_card(t) for t in trips]):
        await message.answer(text, disable_web_page_preview=True)
    await message.answer("Слежу: когда трип заберут, напишу сюда. /steal off — снять.")


async def watch_steals(bot: Bot, bot_state: BotState, triplink: TriplinkClient | None) -> None:
    """Каждый скан: сообщает о трипах окна /steal, которые ушли из свободных; окно в прошлом — снимает."""
    if triplink is None or not bot_state.steal_watches:
        return
    now = now_ny().strftime("%Y-%m-%d %H:%M:%S")
    by_day: dict[tuple[str, str], list[TriplinkTrip]] = {}
    for watch in list(bot_state.steal_watches.values()):
        if watch.end < now or not watch.trips:
            del bot_state.steal_watches[watch.chat_id]
            continue
        key = (watch.date, watch.end)
        if key not in by_day:
            by_day[key] = await triplink.trips(watch.date, watch.end)
        gone = taken(watch, by_day[key])
        if not gone:
            continue
        lines = ["\n" + trip_card(t) for t in gone]
        try:
            for text in chunk_lines(f"🏃 <b>Уже забрали: {len(gone)}</b>", lines):
                await bot.send_message(watch.chat_id, text, disable_web_page_preview=True)
        except TelegramAPIError as e:
            log.warning("Не отправил /steal в %s: %s", watch.chat_id, e)
