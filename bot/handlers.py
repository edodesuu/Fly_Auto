"""Команды бота."""

from aiogram import Bot, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BotCommand, Message

from bot.counties import ANY, parse_route
from bot.formatting import chunk_lines, double_keyboard, double_text, trip_line
from bot.models import Trip
from bot.rules import BIG_PAY
from bot.scanner import Scanner
from bot.state import BotState
from bot.timefilter import TimeWindow, parse_window, split_window

router = Router()

TOP_LIMIT = 20
DOUBLES_LIMIT = 5
TOP_HELP = (
    "Формат: /top [откуда] [куда] [время]\n"
    "Районы: bk (Kings), qn (Queens), mn (New York), bx (Bronx), si (Richmond), * — любой.\n"
    "Время: 8-12, 07:30-10, 22-02.\n"
    "Примеры: /top bk qn · /top mn bx 8-11 · /top * bk · /top 14-18"
)
START = (
    "Слежу за биржей sentry и присылаю новые дабл трипы, трипы от $50 и хорошие трипы.\n"
    "Полное описание — /help"
)
HELP = (
    "<b>Что делает бот</b>\n"
    "Каждые ~20–50 с сканирует биржу свободных трипов sentry и присылает новое:\n"
    "🔗 дабл трипы — pickup-ы ближе 1.5 mi и 30 мин, drop-off-ы ближе 3 mi; кнопка «Общий маршрут»;\n"
    "💎 трипы от $50;\n"
    "🆕 хорошие трипы (до 10 лучших по $/час).\n"
    "Первый скан после запуска только запоминает биржу, без уведомлений.\n\n"
    "<b>Хороший трип</b>\n"
    "до 3 mi — от $18 · 3–10 mi — от $20 · 10–20 mi — от $25 · 20+ mi — от $45.\n"
    "До 20 mi — PU→DO не дольше 30 мин.\n\n"
    "<b>Строка трипа</b>\n"
    "ID (ссылка на маршрут в Google Maps) · время PU–DO · районы · мили · минуты · цена · $/час.\n"
    "Все списки — по времени pickup.\n\n"
    "<b>Команды</b>\n"
    "/top [откуда] [куда] [время] — хорошие трипы, до 20 лучших\n"
    "   районы: bk Kings · qn Queens · mn New York · bx Bronx · si Richmond · * любой\n"
    "   примеры: /top bk qn · /top mn bx 8-11 · /top * bk · /top 14-18\n"
    "/big [время] — трипы от $50\n"
    "/doubles [время] — 5 лучших дабл трипов\n"
    "/time 8-12 — окно времени pickup для всего: уведомлений, /top, /big, /doubles\n"
    "   /time 07:30-10:15 · /time 22-02 (через полночь) · /time off — снять · /time — текущее\n"
    "/status — последний скан, число трипов, окно, ошибки\n"
    "/pause · /resume — выключить/включить уведомления\n"
    "/clear — удалить все сообщения чата, кроме самой команды (Telegram даёт удалять только моложе 48 ч)\n"
    "/help — это описание\n\n"
    "Время в окне, указанное в команде, важнее окна из /time. Окно и пауза сбрасываются при "
    "перезапуске бота."
)

COMMANDS = [
    BotCommand(command="top", description="Хорошие трипы: /top bk qn 8-12"),
    BotCommand(command="big", description="Трипы от $50"),
    BotCommand(command="doubles", description="Дабл трипы"),
    BotCommand(command="time", description="Окно времени pickup: /time 8-12, /time off"),
    BotCommand(command="status", description="Состояние сканера"),
    BotCommand(command="pause", description="Выключить уведомления"),
    BotCommand(command="resume", description="Включить уведомления"),
    BotCommand(command="clear", description="Очистить чат"),
    BotCommand(command="help", description="Описание бота"),
]


@router.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(START)


CLEAR_DEPTH = 2000
DELETE_BATCH = 100  # лимит deleteMessages


@router.message(Command("clear"))
async def clear(message: Message, bot: Bot) -> None:
    """Удаляет сообщения чата, кроме самой команды /clear — пустой чат Telegram скрывает.

    Списка сообщений Bot API не даёт, но ID в личном чате идут подряд, поэтому удаляем диапазон
    до текущего ID. Telegram разрешает удалять только сообщения моложе 48 часов; ненайденные пропускает.
    """
    last = message.message_id - 1
    for top in range(last, max(last - CLEAR_DEPTH, 0), -DELETE_BATCH):
        ids = list(range(top, max(top - DELETE_BATCH, 0), -1))
        try:
            await bot.delete_messages(message.chat.id, ids)
        except TelegramBadRequest:
            pass  # в пачке нечего удалять (старше 48 ч или уже удалено)


@router.message(Command("help"))
async def help_(message: Message) -> None:
    await message.answer(HELP)


def _window(message: Message, bot_state: BotState, override: TimeWindow | None) -> TimeWindow | None:
    """Окно из аргументов команды, иначе окно чата из /time."""
    return override or bot_state.windows.get(message.chat.id)


def _suffix(window: TimeWindow | None) -> str:
    return f" ⏰ {window}" if window else ""


async def _send_list(message: Message, header: str, trips: list[Trip]) -> None:
    for text in chunk_lines(header, [trip_line(t) for t in trips]):
        await message.answer(text, disable_web_page_preview=True)


@router.message(Command("time"))
async def time_window(message: Message, command: CommandObject, bot_state: BotState) -> None:
    args = (command.args or "").strip()
    if args.lower() in ("off", "выкл", "все", "0"):
        bot_state.windows.pop(message.chat.id, None)
        await message.answer("⏰ Окно времени снято — показываю трипы на весь день.")
        return
    if not args:
        current = bot_state.windows.get(message.chat.id)
        await message.answer(f"⏰ Окно: {current or 'не задано'}.\nЗадать: /time 8-12 · снять: /time off")
        return
    window = parse_window(args)
    if window is None:
        await message.answer("Не понял время. Примеры: /time 8-12 · /time 07:30-10:15 · /time 22-02")
        return
    bot_state.windows[message.chat.id] = window
    await message.answer(f"⏰ Окно {window}: уведомления, /top, /big и /doubles — только трипы с pickup в нём.")


@router.message(Command("top"))
async def top(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    override, rest = split_window(command.args)
    route = parse_route(rest)
    if route is None:
        await message.answer(TOP_HELP)
        return
    pickup, dropoff = route
    window = _window(message, bot_state, override)
    trips = scanner.top_good(TOP_LIMIT, pickup, dropoff, window)
    title = "" if (pickup, dropoff) == (ANY, ANY) else f" {_label(pickup)} → {_label(dropoff)}"
    if not trips:
        await message.answer(f"Хороших трипов{title}{_suffix(window)} сейчас нет.")
        return
    await _send_list(message, f"💰 <b>Хорошие трипы{title}</b>{_suffix(window)}", trips)


@router.message(Command("big"))
async def big(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    override, _ = split_window(command.args)
    window = _window(message, bot_state, override)
    trips = scanner.big(window)
    if not trips:
        await message.answer(f"Трипов от ${BIG_PAY:.0f}{_suffix(window)} сейчас нет.")
        return
    await _send_list(message, f"💎 <b>Трипы от ${BIG_PAY:.0f}: {len(trips)}</b>{_suffix(window)}", trips)


def _label(county: str) -> str:
    return "любой" if county == ANY else county


@router.message(Command("doubles"))
async def doubles(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    override, _ = split_window(command.args)
    window = _window(message, bot_state, override)
    found = scanner.doubles(window)
    if not found:
        await message.answer(f"Дабл трипов{_suffix(window)} сейчас нет.")
        return
    best = sorted(sorted(found, key=lambda d: d.total_pay, reverse=True)[:DOUBLES_LIMIT],
                  key=lambda d: d.first.pickup_at)
    for d in best:
        await message.answer(double_text(d), reply_markup=double_keyboard(d), disable_web_page_preview=True)


@router.message(Command("status"))
async def status(message: Message, scanner: Scanner, bot_state: BotState) -> None:
    when = scanner.last_scan_at.strftime("%H:%M:%S NY") if scanner.last_scan_at else "ещё не было"
    paused = "на паузе" if message.chat.id in bot_state.paused else "включены"
    await message.answer(
        f"Последний скан: {when}\n"
        f"Предстоящих трипов на бирже: {len(scanner.upcoming)}\n"
        f"Уведомления: {paused}\n"
        f"Окно времени: {bot_state.windows.get(message.chat.id) or 'весь день'}\n"
        f"Последняя ошибка: {bot_state.last_error or 'нет'}"
    )


@router.message(Command("pause"))
async def pause(message: Message, bot_state: BotState) -> None:
    bot_state.paused.add(message.chat.id)
    await message.answer("⏸ Уведомления на паузе. /resume — включить.")


@router.message(Command("resume"))
async def resume(message: Message, bot_state: BotState) -> None:
    bot_state.paused.discard(message.chat.id)
    await message.answer("▶️ Уведомления включены.")
