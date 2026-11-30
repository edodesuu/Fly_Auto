"""Команды бота."""

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from bot.counties import ANY, parse_route
from bot.formatting import chunk_lines, double_keyboard, double_text, trip_line
from bot.models import Trip
from bot.rules import BIG_PAY
from bot.scanner import Scanner
from bot.state import BotState

router = Router()

TOP_LIMIT = 20
TOP_HELP = (
    "Формат: /top [откуда] [куда]\n"
    "Районы: bk (Kings), qn (Queens), mn (New York), bx (Bronx), si (Richmond), * — любой.\n"
    "Примеры: /top bk qn · /top mn bx · /top * bk · /top qn"
)
HELP = (
    "Слежу за биржей sentry и присылаю новые дабл трипы, трипы от $50 и хорошие трипы.\n\n"
    "Хороший трип: до 3 mi — от $18; 3–10 mi — от $20; 10–20 mi — от $25 и не дольше 30 мин; "
    "20+ mi — от $45.\n\n"
    "/top [откуда] [куда] — хорошие трипы, напр. /top bk qn\n"
    "/big — трипы от $50\n"
    "/doubles — лучшие дабл трипы сейчас\n"
    "/status — состояние сканера\n"
    "/pause — не присылать уведомления\n"
    "/resume — снова присылать"
)


@router.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(HELP)


async def _send_list(message: Message, header: str, trips: list[Trip]) -> None:
    for text in chunk_lines(header, [trip_line(t) for t in trips]):
        await message.answer(text, disable_web_page_preview=True)


@router.message(Command("top"))
async def top(message: Message, command: CommandObject, scanner: Scanner) -> None:
    route = parse_route(command.args)
    if route is None:
        await message.answer(TOP_HELP)
        return
    pickup, dropoff = route
    trips = scanner.top_good(TOP_LIMIT, pickup, dropoff)
    title = "" if (pickup, dropoff) == (ANY, ANY) else f" {_label(pickup)} → {_label(dropoff)}"
    if not trips:
        await message.answer(f"Хороших трипов{title} сейчас нет.")
        return
    await _send_list(message, f"💰 <b>Хорошие трипы{title}</b> (лучшие по $/час):", trips)


@router.message(Command("big"))
async def big(message: Message, scanner: Scanner) -> None:
    trips = scanner.big()
    if not trips:
        await message.answer(f"Трипов от ${BIG_PAY:.0f} сейчас нет.")
        return
    await _send_list(message, f"💎 <b>Трипы от ${BIG_PAY:.0f}: {len(trips)}</b>", trips)


def _label(county: str) -> str:
    return "любой" if county == ANY else county


@router.message(Command("doubles"))
async def doubles(message: Message, scanner: Scanner) -> None:
    found = scanner.doubles()[:5]
    if not found:
        await message.answer("Дабл трипов сейчас нет.")
        return
    for d in found:
        await message.answer(double_text(d), reply_markup=double_keyboard(d), disable_web_page_preview=True)


@router.message(Command("status"))
async def status(message: Message, scanner: Scanner, state: BotState) -> None:
    when = scanner.last_scan_at.strftime("%H:%M:%S NY") if scanner.last_scan_at else "ещё не было"
    paused = "на паузе" if message.chat.id in state.paused else "включены"
    await message.answer(
        f"Последний скан: {when}\n"
        f"Предстоящих трипов на бирже: {len(scanner.upcoming)}\n"
        f"Уведомления: {paused}\n"
        f"Последняя ошибка: {state.last_error or 'нет'}"
    )


@router.message(Command("pause"))
async def pause(message: Message, state: BotState) -> None:
    state.paused.add(message.chat.id)
    await message.answer("⏸ Уведомления на паузе. /resume — включить.")


@router.message(Command("resume"))
async def resume(message: Message, state: BotState) -> None:
    state.paused.discard(message.chat.id)
    await message.answer("▶️ Уведомления включены.")
