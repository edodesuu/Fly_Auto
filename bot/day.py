"""/calc, /find, /reimagine — день водителя: доход к концу смены, «взять сейчас», новое расписание."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape

from bot.asm import Assignment, AsmClient, DriverLocation
from bot.dispatch import driver_schedule, leg_text, now_ny, plan_start, schedule_origin
from bot.finder import FIND_HORIZON_MINUTES, find_now
from bot.fixer import trip_end, trip_start
from bot.formatting import trip_line
from bot.models import Trip
from bot.planner import Leg, Plan, Stop, plan_route
from bot.rules import DAY_TARGET
from bot.scanner import Scanner
from bot.timefilter import TimeWindow


@dataclass
class DayIncome:
    """Доход водителя за день по назначениям ASM (цена — Route Cost)."""

    done: list[Assignment]
    current: list[Assignment]  # идёт сейчас (OR/PU)
    ahead: list[Assignment]  # ещё впереди, pickup в смене
    after_shift: list[Assignment]  # впереди, но pickup после конца смены

    @property
    def total(self) -> float:
        return sum(a.cost for a in self.done + self.current + self.ahead)


def day_income(mine: list[Assignment], trips: dict[str, Trip], shift: TimeWindow | None) -> DayIncome:
    """Делит назначения водителя на выполненные, текущие, впереди в смене и после смены.

    Время pickup — из трипов компании в sentry; трип без данных считаем попадающим в смену.
    """
    income = DayIncome([], [], [], [])
    for a in mine:
        if a.canceled:
            continue
        if a.done:
            income.done.append(a)
        elif a.on_trip:
            income.current.append(a)
        elif shift is not None and a.trip_id in trips and not shift.contains(trips[a.trip_id]):
            income.after_shift.append(a)
        else:
            income.ahead.append(a)
    return income


def shift_hours(shift: TimeWindow) -> float:
    def minutes(hhmm: str) -> int:
        return int(hhmm[:2]) * 60 + int(hhmm[3:5])
    return ((minutes(shift.end) - minutes(shift.start)) % (24 * 60)) / 60


async def build_calc(
    driver: DriverLocation, scanner: Scanner, asm: AsmClient, provider_id: int, shift: TimeWindow | None
) -> DayIncome:
    now = now_ny()
    mine = [a for a in await asm.assignments(now.date()) if a.driver_id == driver.driver_id]
    trips = {t.trip_id: t for t in await scanner.own_trips(provider_id)}
    return day_income(mine, trips, shift)


def calc_text(driver: DriverLocation, shift: TimeWindow | None, income: DayIncome) -> str:
    head = f"💵 <b>Доход за день {escape(driver.name)}</b> ({escape(driver.vehicle)})"
    head += f"\n⏰ смена {shift}" if shift else "\n⏰ смены в ASM на сегодня нет"

    def row(title: str, items: list[Assignment]) -> str:
        return f"{title}: <b>${sum(a.cost for a in items):.2f}</b> ({len(items)})"

    lines = [row("✅ Выполнено", income.done), row("🚕 Сейчас в пути", income.current),
             row("📋 Впереди в смене", income.ahead)]
    parts = [head, "\n".join(lines), f"Итого к концу смены: <b>${income.total:.2f}</b>"]
    if shift is not None:
        hours = shift_hours(shift)
        if hours:
            parts[-1] += f" · ${income.total / hours:.0f}/ч смены ({hours:.1f} ч)"
    gap = DAY_TARGET - income.total
    parts.append(f"До цели ${DAY_TARGET:.0f}: не хватает ${gap:.2f} — /find или /reimagine"
                 if gap > 0 else f"Цель ${DAY_TARGET:.0f} выполнена ✅")
    if income.after_shift:
        parts.append(row("⏭ После конца смены (не в итоге)", income.after_shift) + ": "
                     + ", ".join(escape(a.trip_id) for a in income.after_shift))
    return "\n\n".join(parts)


@dataclass
class FindReport:
    origin: Stop | None
    anchor: Trip | None
    until: Trip | None  # ближайший назначенный трип, к которому надо успеть
    options: list[Leg]


async def build_find(
    driver: DriverLocation, scanner: Scanner, asm: AsmClient, provider_id: int, reserved: set[int]
) -> FindReport:
    """Что взять сейчас: от локации (или DO трипа в пути) с pickup в ближайший час."""
    now = now_ny()
    anchor, rest, _unknown = await driver_schedule(driver, scanner, asm, provider_id, now)
    origin = schedule_origin(driver, anchor, now)
    if origin is None:
        return FindReport(None, anchor, None, [])
    later = [t for t in rest if t.pickup and datetime.fromisoformat(t.pickup_at) > origin.at]
    until = later[0] if later else None
    options = find_now(origin, trip_start(until) if until else None, scanner.upcoming, reserved)
    return FindReport(origin, anchor, until, options)


def find_text(driver: DriverLocation, report: FindReport) -> str:
    head = f"🔎 <b>Взять сейчас — {escape(driver.name)}</b> ({escape(driver.vehicle)})"
    if report.origin is None:
        return f"{head}\n\nУ водителя нет локации в ASM и трипа в пути — не от чего искать."
    at = f"{report.origin.at:%H:%M}"
    if report.anchor is not None:
        head += f"\n🚕 освободится ~{at} после {escape(report.anchor.trip_id)}: {escape(report.anchor.dropoff_address)}"
    else:
        updated = f"{driver.updated_at:%H:%M}" if driver.updated_at else "?"
        head += f"\n📍 от текущей локации (GPS {updated}), сейчас {at}"
    if report.until is not None:
        head += f"\n⏭ успеть к назначенному {escape(report.until.trip_id)} в {report.until.pickup_at[11:16]}"
    if not report.options:
        return f"{head}\n\nНа бирже нет трипов с pickup в ближайшие {FIND_HORIZON_MINUTES} мин, до которых он успевает."
    return "\n\n".join([head] + [leg_text(i, leg) for i, leg in enumerate(report.options, 1)])


@dataclass
class ReimagineReport:
    anchor: Trip | None
    origin: Stop | None
    booked: list[Trip]  # назначенные трипы после текущего
    plan: Plan
    income: DayIncome = field(default_factory=lambda: DayIncome([], [], [], []))  # доход дня сейчас

    @property
    def dropped(self) -> list[Trip]:
        return [t for t in self.booked if t.id not in self.plan.trip_ids]

    @property
    def current_total(self) -> float:
        """Доход за день при нынешнем расписании (как /calc)."""
        return self.income.total

    @property
    def new_total(self) -> float:
        """Доход за день с новым расписанием: выполнено + текущий трип + новый план."""
        return sum(a.cost for a in self.income.done + self.income.current) + self.plan.pay


def reimagine(origin: Stop, booked: list[Trip], market: list[Trip], window: TimeWindow,
              reserved: set[int]) -> Plan:
    """Новое расписание с нуля от origin: назначенные трипы — такие же кандидаты, как биржа."""
    booked_ids = {t.id for t in booked}
    return plan_route(origin.point, origin.at, market + booked, window, reserved - booked_ids)


async def build_reimagine(
    driver: DriverLocation, window: TimeWindow, scanner: Scanner, asm: AsmClient, provider_id: int,
    reserved: set[int],
) -> ReimagineReport:
    now = now_ny()
    anchor, rest, _unknown = await driver_schedule(driver, scanner, asm, provider_id, now)
    income = await build_calc(driver, scanner, asm, provider_id, window)
    origin = trip_end(anchor) if anchor is not None and anchor.dropoff else schedule_origin(driver, None, now)
    if origin is None:
        return ReimagineReport(anchor, None, rest, Plan(), income)
    origin = Stop(origin.point, max(origin.at, plan_start(window, now)))
    plan = reimagine(origin, rest, scanner.upcoming, window, reserved)
    return ReimagineReport(anchor, origin, rest, plan, income)


def reimagine_text(driver: DriverLocation, window: TimeWindow, report: ReimagineReport) -> str:
    head = f"🌀 <b>Новое расписание {escape(driver.name)}</b> ({escape(driver.vehicle)}) ⏰ {window}"
    if report.anchor is not None:
        head += "\n🚕 От текущего трипа: " + trip_line(report.anchor)
    elif report.origin is not None:
        head += "\n📍 Трипа в пути нет — от текущей локации"
    if report.origin is None:
        return f"{head}\n\nУ водителя нет локации в ASM и трипа в пути — не от чего строить."
    old_pay = sum(t.pay for t in report.booked if window.contains(t))
    plan = report.plan
    gain = report.new_total - report.current_total
    verdict = "✅ выгоднее" if gain > 0 else "⚠️ не выгоднее — лучше оставить как есть"
    parts = [head, (
        f"💵 <b>Доход за день</b> (выполнено + в пути + впереди в окне):\n"
        f"   сейчас: ${report.current_total:.2f}\n"
        f"   с новым расписанием: <b>${report.new_total:.2f}</b> ({gain:+.2f}) {verdict}\n"
        f"Остаток дня: было назначено ${old_pay:.2f} → новое ${plan.pay:.2f}, трипов {len(plan.trip_ids)} · "
        f"<b>${plan.per_hour:.0f}/ч</b>"
    )]
    booked_ids = {t.id for t in report.booked}
    parts += [leg_text(i, leg, lambda t: "📌 " if t.id in booked_ids else "🆕 ")
              for i, leg in enumerate(plan.legs, 1)]
    if report.dropped:
        parts.append("❌ <b>Снять с водителя:</b>\n" + "\n".join("   " + trip_line(t) for t in report.dropped))
    parts.append("📌 уже назначен · 🆕 взять с биржи")
    return "\n\n".join(parts)
