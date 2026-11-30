"""Команды бота."""

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from bot.formatting import chunk_lines, double_keyboard, double_text, trip_line
from bot.scanner import Scanner
from bot.state import BotState

router = Router()

HELP = (
    "Слежу за биржей sentry и присылаю новые дабл трипы и выгодные трипы.\n\n"
    "/top [N] — топ трипов по $/миле (по умолчанию 15)\n"
    "/doubles — лучшие дабл трипы сейчас\n"
    "/status — состояние сканера\n"
    "/pause — не присылать уведомления\n"
    "/resume — снова присылать"
)


@router.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("top"))
async def top(message: Message, command: CommandObject, scanner: Scanner) -> None:
    n = int(command.args) if command.args and command.args.isdigit() else 15
    trips = scanner.top_by_pay_per_mile(min(n, 100))
    if not trips:
        await message.answer("Пока нет данных — дождись первого скана.")
        return
    for text in chunk_lines(f"💰 <b>Топ {len(trips)} по $/миле</b>", [trip_line(t) for t in trips]):
        await message.answer(text, disable_web_page_preview=True)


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
