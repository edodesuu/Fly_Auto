"""Команды бота."""

from aiogram import Bot, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BotCommand, Message

from bot.counties import ANY, parse_route
from bot.formatting import chunk_lines, group_keyboard, group_text, trip_line
from bot.models import Trip
from bot.rules import BIG_PAY
from bot.scanner import Scanner
from bot.state import BotState
from bot.timefilter import TimeWindow, parse_window, split_window

router = Router()

TOP_LIMIT = 20
GROUPS_LIMIT = 15
TOKEN_HELP = (
    "Формат: /token &lt;токен&gt;\n"
    "Войди в nemt.sentryms.com в браузере (с captcha), открой DevTools (F12) → Application → Cookies → "
    "nemt.sentryms.com и скопируй значение <code>Ambulette-Rest-Authorization</code>. "
    "Сообщение с токеном бот удалит. Браузер и бот будут работать в одной сессии — не выходи из sentry "
    "кнопкой Logout, иначе токен умрёт."
)
TOP_HELP = (
    "Формат: /top [откуда] [куда] [время]\n"
    "Районы: bk (Kings), qn (Queens), mn (New York), bx (Bronx), si (Richmond), * — любой.\n"
    "Время: 8-12, 07:30-10, 22-02.\n"
    "Примеры: /top bk qn · /top mn bx 8-11 · /top * bk · /top 14-18"
)
START = (
    f"Слежу за биржей sentry и присылаю новые триплы и мульти, трипы от ${BIG_PAY:.0f} и хорошие трипы.\n"
    "Полное описание — /help"
)
HELP = (
    "<b>Что делает бот</b>\n"
    "Каждые ~20–50 с сканирует биржу свободных трипов sentry и присылает новое:\n"
    "🔗 триплы и мульти (3+ трипа) от $70/ч — pickup-ы ближе 1.5 mi и 30 мин, drop-off-ы ближе 3 mi, "
    "до 4 пассажиров; кнопка «Общий маршрут». Даблы — только по /doubles;\n"
    f"💎 трипы от ${BIG_PAY:.0f};\n"
    "🆕 хорошие трипы (до 10 лучших по $/час) — только после /alerts on;\n"
    "🚫 отмены назначенных трипов в ASM (проверка раз в минуту).\n"
    "Первый скан после запуска только запоминает биржу, без уведомлений.\n\n"
    "<b>Хороший трип</b>\n"
    "до 3 mi — от $18 · 3–10 mi — от $20 · 10–20 mi — от $25 · 20+ mi — от $45.\n"
    "До 20 mi — PU→DO не дольше 30 мин.\n\n"
    "<b>Строка трипа</b>\n"
    "ID (ссылка на маршрут в Google Maps) · время PU–DO · районы · мили · минуты · 👥 пассажиры (♿ — wheelchair) · цена · $/час.\n"
    "Все списки — по времени pickup.\n\n"
    "<b>Команды</b>\n"
    "/top [откуда] [куда] [время] — хорошие трипы, до 20 лучших\n"
    "   районы: bk Kings · qn Queens · mn New York · bx Bronx · si Richmond · * любой\n"
    "   примеры: /top bk qn · /top mn bx 8-11 · /top * bk · /top 14-18\n"
    f"/big [время] — трипы от ${BIG_PAY:.0f}\n"
    "/doubles [откуда] [куда] [время] — все дабл трипы, напр. /doubles bk qn 8-12\n"
    "/triples [откуда] [куда] [время] — по 3 трипа на одну машину\n"
    "/multi [откуда] [куда] [время] — 3 и больше трипов по одному маршруту\n"
    "   группы не фильтруются по цене — главное, что по пути; каждый трип только в одной группе\n"
    "/fix &lt;имя&gt; [время] — проверить назначенные водителю трипы (от трипа в пути) и предложить, "
    "какие убрать и на какие трипы биржи заменить, напр. /fix Kozim 10-14\n"
    "/find &lt;имя&gt; — что водитель может взять прямо сейчас: от его локации (или DO трипа в пути), "
    "pickup в ближайший час, с запасом до следующего назначенного; до 5 вариантов по $/ч\n"
    "/reimagine &lt;имя&gt; [время] — новое расписание с нуля от текущего трипа (OR/PU): назначенные "
    "трипы и биржа на равных; покажет, что снять с водителя и что взять\n"
    "/calc &lt;имя&gt; — доход водителя к концу смены по текущему расписанию ASM\n"
    "   без [время] /driver, /fix, /reimagine берут смену водителя из ASM\n"
    "/steal [время] — свободные трипы triplink с pickup в ближайший час (NY) или с указанного времени, "
    "напр. /steal 6: PU/DO, мили, адреса, пассажир, телефон; бот напишет, когда трип заберут · "
    "/steal off — снять\n"
    "/alerts on|off — присылать ли новые хорошие трипы (по умолчанию выключено)\n"
    "/driver &lt;имя&gt; [время] — план трипов под водителя из ASM, напр. /driver Kozim 8-12: от его "
    "локации цепочка с упором на мульти/триплы/даблы; бот следит и шлёт замену, если трип ушёл или "
    "нашлось лучше\n"
    "/drivers — за кем слежу · /driver_off [имя] — снять (без имени — всех)\n"
    "/time 8-12 — окно времени pickup для всего: уведомлений и всех списков\n"
    "   /time 07:30-10:15 · /time 22-02 (через полночь) · /time off — снять · /time — текущее\n"
    "/token &lt;токен&gt; — токен sentry из браузера, если вход упёрся в captcha (подробно: /token)\n"
    "/status — последний скан, число трипов, окно, ошибки\n"
    "/pause · /resume — выключить/включить уведомления\n"
    "/clear — удалить все сообщения чата, кроме самой команды (Telegram даёт удалять только моложе 48 ч)\n"
    "/help — это описание\n\n"
    "Время в окне, указанное в команде, важнее окна из /time. Окно и пауза сбрасываются при "
    "перезапуске бота."
)

COMMANDS = [
    BotCommand(command="top", description="Хорошие трипы: /top bk qn 8-12"),
    BotCommand(command="big", description=f"Трипы от ${BIG_PAY:.0f}"),
    BotCommand(command="doubles", description="Дабл трипы: /doubles bk qn 8-12"),
    BotCommand(command="triples", description="Трипл трипы (3 по одному маршруту)"),
    BotCommand(command="multi", description="3+ трипа по одному маршруту"),
    BotCommand(command="driver", description="План под водителя: /driver Kozim 8-12"),
    BotCommand(command="drivers", description="За какими водителями слежу"),
    BotCommand(command="fix", description="Что заменить в расписании: /fix Kozim 10-14"),
    BotCommand(command="find", description="Что взять водителю прямо сейчас: /find Kozim"),
    BotCommand(command="reimagine", description="Новое расписание от текущего трипа"),
    BotCommand(command="calc", description="Доход водителя к концу смены"),
    BotCommand(command="steal", description="Свободные трипы triplink на час: /steal 6"),
    BotCommand(command="alerts", description="Уведомления о хороших трипах: on/off"),
    BotCommand(command="driver_off", description="Снять слежение за водителем"),
    BotCommand(command="time", description="Окно времени pickup: /time 8-12, /time off"),
    BotCommand(command="token", description="Токен sentry из браузера (при captcha)"),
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
    await message.answer(f"⏰ Окно {window}: уведомления и все списки — только трипы с pickup в нём.")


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


async def _send_groups(
    message: Message,
    command: CommandObject,
    scanner: Scanner,
    bot_state: BotState,
    min_size: int,
    max_size: int | None,
    name: str,
) -> None:
    """Общий обработчик /doubles, /triples, /multi: районы и время как в /top, все группы по времени."""
    override, rest = split_window(command.args)
    route = parse_route(rest)
    if route is None:
        await message.answer(TOP_HELP)
        return
    pickup, dropoff = route
    window = _window(message, bot_state, override)
    found = scanner.groups(min_size, max_size, pickup, dropoff, window)
    title = f"{name}{_route_title(pickup, dropoff)}{_suffix(window)}"
    if not found:
        await message.answer(f"{title}: сейчас нет.")
        return
    shown = found[:GROUPS_LIMIT]
    more = f", показываю первые {len(shown)}" if len(found) > len(shown) else ""
    await message.answer(f"🔗 <b>{title}: {len(found)}</b>{more}")
    for g in shown:
        await message.answer(group_text(g), reply_markup=group_keyboard(g), disable_web_page_preview=True)


def _route_title(pickup: str, dropoff: str) -> str:
    return "" if (pickup, dropoff) == (ANY, ANY) else f" {_label(pickup)} → {_label(dropoff)}"


@router.message(Command("doubles"))
async def doubles(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    await _send_groups(message, command, scanner, bot_state, 2, 2, "Дабл трипы")


@router.message(Command("triples"))
async def triples(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    await _send_groups(message, command, scanner, bot_state, 3, 3, "Трипл трипы")


@router.message(Command("multi"))
async def multi(message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState) -> None:
    await _send_groups(message, command, scanner, bot_state, 3, None, "Мульти (3+)")


@router.message(Command("token"))
async def token(message: Message, command: CommandObject, scanner: Scanner) -> None:
    """Токен сессии sentry из браузера — когда вход логином упёрся в captcha."""
    value = (command.args or "").strip()
    if not value:
        await message.answer(TOKEN_HELP)
        return
    scanner.client.set_token(value)
    try:
        await message.delete()  # токен — доступ к данным пациентов, в чате не оставляем
    except TelegramBadRequest:
        pass
    await message.answer("🔑 Токен sentry принят, следующий скан пойдёт с ним. Проверка: /status")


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


@router.message(Command("alerts"))
async def alerts(message: Message, command: CommandObject, bot_state: BotState) -> None:
    arg = (command.args or "").strip().lower()
    if arg in ("on", "вкл"):
        bot_state.good_alerts.add(message.chat.id)
    elif arg in ("off", "выкл"):
        bot_state.good_alerts.discard(message.chat.id)
    on = message.chat.id in bot_state.good_alerts
    await message.answer(
        f"🆕 Уведомления о новых хороших трипах: {'включены' if on else 'выключены'}.\n"
        f"Триплы/мульти, трипы от ${BIG_PAY:.0f} и отмены в ASM приходят всегда (кроме /pause). /alerts on · /alerts off"
    )


@router.message(Command("pause"))
async def pause(message: Message, bot_state: BotState) -> None:
    bot_state.paused.add(message.chat.id)
    await message.answer("⏸ Уведомления на паузе. /resume — включить.")


@router.message(Command("resume"))
async def resume(message: Message, bot_state: BotState) -> None:
    bot_state.paused.discard(message.chat.id)
    await message.answer("▶️ Уведомления включены.")
