"""Команды /driver, /find, /fix, /calc, /reimagine, /drivers, /driver_off — план трипов под водителя из ASM."""

import logging

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.asm import AsmClient, DriverLocation, find_driver
from bot.day import build_calc, build_find, build_reimagine, calc_text, find_text, reimagine_text
from bot.dispatch import build_fix, fix_text, now_ny, plan_for, plan_route_link, plan_text
from bot.formatting import chunk_lines
from bot.scanner import Scanner
from bot.state import BotState, DriverWatch
from bot.timefilter import TimeWindow, split_window

log = logging.getLogger(__name__)
router = Router()

DEFAULT_WINDOW = TimeWindow("00:00", "23:59")
FIND_USAGE = "Формат: /find &lt;имя или фамилия&gt;, напр. /find Kozim"
CALC_USAGE = "Формат: /calc &lt;имя или фамилия&gt; [смена], напр. /calc Kozim"
REIMAGINE_USAGE = "Формат: /reimagine &lt;имя или фамилия&gt; [время], напр. /reimagine Kozim"
FIX_USAGE = "Формат: /fix &lt;имя или фамилия&gt; [время], напр. /fix Kozim 10-14"
USAGE = "Формат: /driver &lt;имя или фамилия&gt; [время], напр. /driver Kozim 8-12"


def route_keyboard(driver: DriverLocation, watch: DriverWatch) -> InlineKeyboardMarkup | None:
    link = plan_route_link(driver, watch.plan)
    if link is None:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗺 Маршрут водителя", url=link)]])


async def send_plan(bot: Bot, driver: DriverLocation, watch: DriverWatch, title: str) -> None:
    """Отправляет план в чат слежения; кнопка маршрута — под последним куском."""
    texts = chunk_lines("", plan_text(driver, watch.window, watch.plan, title).split("\n"))
    for i, text in enumerate(texts):
        keyboard = route_keyboard(driver, watch) if i == len(texts) - 1 else None
        await bot.send_message(watch.chat_id, text, reply_markup=keyboard, disable_web_page_preview=True)


async def _resolve_driver(
    message: Message, args: str | None, asm: AsmClient | None, usage: str
) -> tuple[DriverLocation, TimeWindow] | None:
    """Разбирает «имя [время]» и находит одного водителя в ASM; иначе отвечает и возвращает None.

    Окно — из команды, иначе смена водителя в ASM, иначе весь день.
    """
    if asm is None:
        await message.answer("ASM не подключён: нет ASM_DB_PASSWORD в .env.")
        return None
    window, name = split_window(args)
    if not name:
        await message.answer(usage)
        return None
    try:
        found = find_driver(await asm.drivers(), name)
    except Exception as e:  # noqa: BLE001 — показать причину диспетчеру
        await message.answer(f"Не смог прочитать водителей из ASM: {e}")
        return None
    if not found:
        await message.answer(f"Водитель «{name}» в ASM не найден.")
        return None
    if len(found) > 1:
        names = "\n".join(f"• {d.name} ({d.vehicle})" for d in found[:15])
        await message.answer(f"Нашлось несколько, уточни:\n{names}")
        return None
    driver = found[0]
    if window is None:
        # Без окна в команде — смена водителя из ASM на сегодня.
        try:
            window = (await asm.shifts(now_ny().date())).get(driver.driver_id)
        except Exception as e:  # noqa: BLE001 — без смены работаем на весь день
            log.warning("Смены ASM не прочитались: %s", e)
    return driver, window or DEFAULT_WINDOW


@router.message(Command("driver"))
async def driver_cmd(
    message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState,
    asm: AsmClient | None, provider_id: int,
) -> None:
    resolved = await _resolve_driver(message, command.args, asm, USAGE)
    if resolved is None or asm is None:
        return
    driver, window = resolved
    plan = await plan_for(driver, window, scanner, asm, provider_id,
                          bot_state.reserved_trip_ids(except_driver=driver.driver_id))
    watch = DriverWatch(message.chat.id, driver.driver_id, driver.name, window, plan)
    bot_state.watches[driver.driver_id] = watch
    assert message.bot
    await send_plan(message.bot, driver, watch, "🚗 План")
    await message.answer("Слежу: пришлю замену, если появится вариант лучше. Снять: /driver_off "
                         + driver.name.split(",")[0].title())


@router.message(Command("fix"))
async def fix_cmd(
    message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState,
    asm: AsmClient | None, provider_id: int,
) -> None:
    resolved = await _resolve_driver(message, command.args, asm, FIX_USAGE)
    if resolved is None or asm is None:
        return
    driver, window = resolved
    try:
        report = await build_fix(driver, window, scanner, asm, provider_id,
                                 bot_state.reserved_trip_ids(except_driver=driver.driver_id))
    except Exception as e:  # noqa: BLE001 — показать причину диспетчеру
        await message.answer(f"Не смог проверить расписание: {e}")
        return
    for text in chunk_lines("", fix_text(driver, window, report).split("\n")):
        await message.answer(text, disable_web_page_preview=True)


async def _reply(message: Message, text: str) -> None:
    for chunk in chunk_lines("", text.split("\n")):
        await message.answer(chunk, disable_web_page_preview=True)


@router.message(Command("find"))
async def find_cmd(
    message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState,
    asm: AsmClient | None, provider_id: int,
) -> None:
    resolved = await _resolve_driver(message, command.args, asm, FIND_USAGE)
    if resolved is None or asm is None:
        return
    driver, _window = resolved
    try:
        report = await build_find(driver, scanner, asm, provider_id,
                                  bot_state.reserved_trip_ids(except_driver=driver.driver_id))
    except Exception as e:  # noqa: BLE001 — показать причину диспетчеру
        await message.answer(f"Не смог подобрать трипы: {e}")
        return
    await _reply(message, find_text(driver, report))


@router.message(Command("calc"))
async def calc_cmd(
    message: Message, command: CommandObject, scanner: Scanner, asm: AsmClient | None, provider_id: int,
) -> None:
    resolved = await _resolve_driver(message, command.args, asm, CALC_USAGE)
    if resolved is None or asm is None:
        return
    driver, window = resolved
    shift = None if window == DEFAULT_WINDOW else window
    try:
        income = await build_calc(driver, scanner, asm, provider_id, shift)
    except Exception as e:  # noqa: BLE001 — показать причину диспетчеру
        await message.answer(f"Не смог посчитать доход: {e}")
        return
    await _reply(message, calc_text(driver, shift, income))


@router.message(Command("reimagine"))
async def reimagine_cmd(
    message: Message, command: CommandObject, scanner: Scanner, bot_state: BotState,
    asm: AsmClient | None, provider_id: int,
) -> None:
    resolved = await _resolve_driver(message, command.args, asm, REIMAGINE_USAGE)
    if resolved is None or asm is None:
        return
    driver, window = resolved
    try:
        report = await build_reimagine(driver, window, scanner, asm, provider_id,
                                       bot_state.reserved_trip_ids(except_driver=driver.driver_id))
    except Exception as e:  # noqa: BLE001 — показать причину диспетчеру
        await message.answer(f"Не смог перестроить расписание: {e}")
        return
    await _reply(message, reimagine_text(driver, window, report))


@router.message(Command("drivers"))
async def drivers_cmd(message: Message, bot_state: BotState) -> None:
    if not bot_state.watches:
        await message.answer("Слежений нет. Начать: /driver Kozim 8-12")
        return
    lines = [
        f"• {w.driver_name} ⏰ {w.window} — ${w.plan.pay:.2f}, трипов {len(w.plan.trip_ids)}"
        for w in bot_state.watches.values()
    ]
    await message.answer("🚗 <b>Слежу за водителями</b>\n" + "\n".join(lines))


@router.message(Command("driver_off"))
async def driver_off_cmd(message: Message, command: CommandObject, bot_state: BotState) -> None:
    query = (command.args or "").strip().lower()
    removed = [
        did for did, w in bot_state.watches.items()
        if not query or query in w.driver_name.lower()
    ]
    for did in removed:
        bot_state.watches.pop(did)
    await message.answer(f"Снято слежений: {len(removed)}.")
