"""Постоянные настройки Reborn и сводки по назначениям ASM."""

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from secrets import token_hex

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.asm import AsmClient, find_driver
from bot.dispatch import now_ny
from bot.formatting import chunk_lines
from bot.handlers import clear
from bot.sentry import SentryClient, SentryError

router = Router()
log = logging.getLogger(__name__)
COMMANDS = [
    BotCommand(command="statistics", description="Маршруты ASM за день"),
    BotCommand(command="profit", description="Выручка ASM за день, неделю или месяц"),
    BotCommand(command="autofix", description="Настройка автоматических замен"),
    BotCommand(command="fill", description="Настройка заполнения свободных окон"),
    BotCommand(command="big", description="Автовзятие поездок от $44: on/off"),
    BotCommand(command="token", description="Подключить сессию Firefox для Sentry"),
    BotCommand(command="double", description="Настройка даблов водителя"),
    BotCommand(command="lock", description="Разрешённые районы водителя"),
    BotCommand(command="blacklist", description="Запрещённые зоны водителя"),
    BotCommand(command="clear", description="Очистить сообщения бота"),
]
router.message.register(clear, Command("clear"))


class RebornSettings:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS settings (
                    mode TEXT, driver_id TEXT, zone TEXT, enabled INTEGER NOT NULL,
                    PRIMARY KEY (mode, driver_id, zone)
                )"""
            )

    def set(self, mode: str, driver_id: str, zone: str, enabled: bool) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT INTO settings VALUES (?, ?, ?, ?)
                   ON CONFLICT (mode, driver_id, zone) DO UPDATE SET enabled = excluded.enabled""",
                (mode, driver_id, zone, enabled),
            )

    def enabled(self, mode: str, driver_id: str = "", zone: str = "") -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT enabled FROM settings WHERE mode = ? AND driver_id = ? AND zone = ?",
                (mode, driver_id, zone),
            ).fetchone()
        return bool(row[0]) if row is not None else mode == "double" and bool(driver_id)

    def snapshot(self) -> dict[tuple[str, str, str], bool]:
        with closing(sqlite3.connect(self.path)) as db:
            return {
                (mode, driver_id, zone): bool(enabled)
                for mode, driver_id, zone, enabled in db.execute(
                    "SELECT mode, driver_id, zone, enabled FROM settings"
                )
            }


@dataclass
class PendingDriver:
    nonce: str
    mode: str
    zone: str
    enabled: bool
    driver_ids: list[str]


DriverChoices = dict[tuple[int, int], PendingDriver]


@router.message(Command("autofix", "fill", "big", "double", "lock", "blacklist"))
async def setting(
    message: Message, command: CommandObject, asm: AsmClient | None,
    reborn_settings: RebornSettings, driver_choices: DriverChoices,
) -> None:
    mode = command.command.lower()
    words = (command.args or "").split()
    if mode == "big" and (len(words) != 1 or words[0].lower() not in {"on", "off"}):
        await message.answer("Формат /big on|off")
        return
    if message.from_user is None:
        return
    key = (message.chat.id, message.from_user.id)
    driver_choices.pop(key, None)
    if not words or words[-1].lower() not in ("on", "off"):
        await message.answer(f"Формат /{mode} [зона] [водитель] on|off")
        return
    enabled = words.pop().lower() == "on"
    zone = ""
    if mode in ("lock", "blacklist"):
        if len(words) < 2:
            await message.answer(f"Формат /{mode} <зона> <водитель> on|off")
            return
        zone = words.pop(0).lower()
        if mode == "lock" and zone not in {"bk", "qn", "ny", "bx"}:
            await message.answer("Районы для /lock: bk, qn, ny, bx.")
            return
    if not words and mode in ("big", "autofix", "fill"):
        if mode == "big" and enabled and asm is None:
            await message.answer("Для /big требуется подключение ASM, чтобы подтвердить взятые поездки.")
            return
        await save_setting(message, reborn_settings, mode, "", zone, enabled)
        return
    if not words or asm is None:
        await message.answer("Укажи имя водителя. Для поиска требуется подключение к ASM.")
        return
    try:
        matches = find_driver(await asm.drivers(), " ".join(words))
    except Exception:
        log.exception("Не удалось загрузить водителей")
        await message.answer("Не удалось загрузить водителей из ASM.")
        return
    if not matches:
        await message.answer("Водитель не найден в ASM.")
        return
    if len(matches) == 1:
        await save_setting(message, reborn_settings, mode, matches[0].driver_id, zone, enabled)
        return
    nonce = token_hex(8)
    driver_choices[key] = PendingDriver(nonce, mode, zone, enabled, [driver.driver_id for driver in matches])
    for start in range(0, len(matches), 15):
        buttons = [
            [InlineKeyboardButton(text=f"{driver.name} ({driver.vehicle})",
                                  callback_data=f"reborn-driver:{nonce}:{index}")]
            for index, driver in enumerate(matches[start:start + 15], start)
        ]
        await message.answer("Выбери водителя.", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(F.data.startswith("reborn-driver:"))
async def choose_driver(
    query: CallbackQuery, reborn_settings: RebornSettings, driver_choices: DriverChoices,
) -> None:
    message = query.message
    if not isinstance(message, Message) or query.data is None:
        await query.answer()
        return
    key = (message.chat.id, query.from_user.id)
    pending = driver_choices.get(key)
    try:
        _, nonce, raw_index = query.data.split(":")
        index = int(raw_index)
    except ValueError:
        await query.answer("Некорректный выбор.")
        return
    if pending is None or pending.nonce != nonce or not 0 <= index < len(pending.driver_ids):
        await query.answer("Этот выбор недоступен.")
        return
    await query.answer()
    if await save_setting(
        message, reborn_settings, pending.mode, pending.driver_ids[index], pending.zone,
        pending.enabled,
    ):
        driver_choices.pop(key, None)
        await message.edit_reply_markup(reply_markup=None)


async def save_setting(
    message: Message, settings: RebornSettings, mode: str, driver_id: str, zone: str, enabled: bool,
) -> bool:
    try:
        settings.set(mode, driver_id, zone, enabled)
    except sqlite3.Error:
        log.exception("Не удалось сохранить настройку Reborn")
        await message.answer("Не удалось сохранить настройку.")
        return False
    if mode == "big" and enabled:
        await message.answer("/big on — трипы от $44 будут взяты на компанию и появятся в ASM без водителя.")
    else:
        await message.answer(f"/{mode} {'on' if enabled else 'off'} — настройка сохранена.")
    return True


@router.message(Command("statistics", "profit"))
async def report(
    message: Message, command: CommandObject, asm: AsmClient | None,
    sentry: SentryClient, provider_id: int,
) -> None:
    statistics = command.command.lower() == "statistics"
    args = (command.args or "").split()
    period = args.pop(0).lower() if args and args[0].lower() in {"daily", "weekly", "monthly"} else "daily"
    today = now_ny().date()
    try:
        day = date.fromisoformat(args[0]) if args else today
        if len(args) > 1 or (statistics and period != "daily") or day > today:
            raise ValueError
    except ValueError:
        await message.answer("Формат /statistics [ГГГГ-ММ-ДД] или /profit [daily|weekly|monthly] [ГГГГ-ММ-ДД]")
        return
    if asm is None:
        await message.answer("ASM не подключён.")
        return

    first = last = day
    if period == "weekly":
        first = day - timedelta(days=day.weekday())
        last = min(today, first + timedelta(days=6))
    elif period == "monthly":
        first = day.replace(day=1)
        last = min(today, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1))
    try:
        names = {driver.driver_id: driver.name for driver in await asm.drivers()}
        scheduled = {}
        if statistics:
            try:
                scheduled = {
                    trip.trip_id: trip.pickup_at[11:16]
                    for trip in await sentry.fetch_own_trips(
                        provider_id, day.isoformat(), (day + timedelta(days=1)).isoformat(),
                    )
                    if trip.pickup_at[:10] == day.isoformat()
                }
            except SentryError:
                log.warning("Плановое время Sentry недоступно для /statistics")
        lines = []
        totals: dict[str, float] = {}
        while first <= last:
            routes = await asm.assignments(first, include_unassigned=statistics)
            if statistics:
                canceled = sum(route.canceled for route in routes)
                lines.append(f"Маршрутов {len(routes)}, отменено {canceled}")
                for route in routes:
                    driver = names.get(route.driver_id, route.driver_id) or "без водителя"
                    status = "отмена" if route.canceled else route.route_status or "без статуса"
                    pickup = scheduled.get(route.trip_id)
                    if not pickup and route.actual_pickup:
                        pickup = f"{route.actual_pickup[11:16]} факт"
                    lines.append(f"{route.trip_id} · {pickup or '—'} · {driver} · {status}")
            else:
                for route in routes:
                    if route.done:
                        totals[route.driver_id] = totals.get(route.driver_id, 0.0) + route.cost
            first += timedelta(days=1)
    except Exception:
        log.exception("Не удалось загрузить отчёт ASM")
        await message.answer("Не удалось загрузить отчёт из ASM.")
        return
    if not statistics:
        lines = [
            f"{names.get(driver_id, driver_id)} — ${amount:,.2f}"
            for driver_id, amount in sorted(totals.items(), key=lambda entry: entry[1], reverse=True)
        ]
    title = f"Маршруты ASM за {day}" if statistics else f"Выполненные поездки · {period} · на {day}"
    for part in chunk_lines(title, lines or ["Выполненных поездок нет."]):
        await message.answer(part, parse_mode=None)
