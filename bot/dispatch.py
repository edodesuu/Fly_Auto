"""Связка ASM (локации водителей) + биржа (трипы) + планировщик: план и его пересчёт."""

from dataclasses import dataclass, replace
from datetime import datetime
from html import escape

from bot.asm import Assignment, AsmClient, DriverLocation
from bot.finder import Gap, find_in_gaps
from bot.fixer import Swap, suggest_swaps, trip_end
from bot.formatting import trip_line
from bot.models import Point, Trip
from bot.planner import Plan, Stop, plan_route
from bot.rules import DAY_TARGET
from bot.scanner import NY, Scanner
from bot.scoring import maps_link
from bot.timefilter import TimeWindow

GROUP_LABEL = {1: "", 2: "🔗 ДАБЛ ", 3: "🔗 ТРИПЛ "}


def now_ny() -> datetime:
    """Текущее нью-йоркское время без зоны — как строки времени в sentry."""
    return datetime.now(NY).replace(tzinfo=None)


def plan_start(window: TimeWindow, now: datetime) -> datetime:
    """План строим с начала окна или с текущего момента, если окно уже началось."""
    start = datetime.combine(now.date(), datetime.strptime(window.start, "%H:%M").time())
    return max(start, now)


def route_start(
    driver: DriverLocation,
    assignments: list[Assignment],
    own_trips: list[Trip],
    window: TimeWindow,
    now: datetime,
) -> tuple[Point | None, datetime, Trip | None]:
    """Откуда и с какого момента строить план.

    Если у водителя есть активные назначенные трипы — от DO последнего из них (по плановому DO),
    не раньше его окончания. Иначе — от текущей локации машины.
    """
    start_at = plan_start(window, now)
    mine = {a.trip_id for a in assignments if a.driver_id == driver.driver_id and a.active}
    booked = [t for t in own_trips if t.trip_id in mine and t.dropoff is not None]
    if not booked:
        return driver.point, start_at, None
    last = max(booked, key=lambda t: t.dropoff_at or t.pickup_at)
    end = datetime.fromisoformat(last.dropoff_at or last.pickup_at)
    return last.dropoff, max(start_at, end), last


async def plan_for(
    driver: DriverLocation,
    window: TimeWindow,
    scanner: Scanner,
    asm: AsmClient,
    provider_id: int,
    reserved: set[int],
) -> Plan:
    now = now_ny()
    assignments = await asm.assignments(now.date())
    own = await scanner.own_trips(provider_id)
    start, start_at, after = route_start(driver, assignments, own, window, now)
    if start is None:
        return Plan()
    plan = plan_route(start, start_at, scanner.upcoming, window, reserved)
    plan.after = after
    return plan


@dataclass
class FixReport:
    anchor: Trip | None  # трип в пути (PU)
    schedule: list[Trip]  # остальные активные трипы водителя по времени
    swaps: list[Swap]
    unknown: list[str]  # назначенные трипы, которых нет в данных sentry


async def driver_schedule(
    driver: DriverLocation, scanner: Scanner, asm: AsmClient, provider_id: int, now: datetime
) -> tuple[Trip | None, list[Trip], list[str]]:
    """Трип в пути (PU), остальные активные трипы водителя по времени и трипы без данных sentry."""
    mine = [a for a in await asm.assignments(now.date()) if a.driver_id == driver.driver_id and a.active]
    own = {t.trip_id: t for t in await scanner.own_trips(provider_id)}
    # Цена у трипов компании в sentry не приходит — берём Route Cost из ASM.
    trips = {a.trip_id: replace(own[a.trip_id], pay=a.cost) for a in mine if a.trip_id in own}
    unknown = [a.trip_id for a in mine if a.trip_id not in own]
    picked = [trips[a.trip_id] for a in mine if a.picked_up and a.trip_id in trips]
    anchor = max(picked, key=lambda t: t.pickup_at) if picked else None
    rest = sorted(
        (t for t in trips.values() if t is not anchor and (anchor is None or t.pickup_at >= anchor.pickup_at)),
        key=lambda t: t.pickup_at,
    )
    return anchor, rest, unknown


def schedule_origin(driver: DriverLocation, anchor: Trip | None, now: datetime) -> Stop | None:
    """Откуда водитель стартует: конец трипа в пути, иначе текущая локация машины."""
    if anchor is not None and anchor.dropoff is not None:
        return trip_end(anchor)
    if driver.point is not None:
        return Stop(driver.point, now)
    return None


async def build_fix(
    driver: DriverLocation,
    window: TimeWindow,
    scanner: Scanner,
    asm: AsmClient,
    provider_id: int,
    reserved: set[int],
) -> FixReport:
    """Расписание водителя от трипа в пути и замены из биржи для трипов в окне."""
    now = now_ny()
    anchor, rest, unknown = await driver_schedule(driver, scanner, asm, provider_id, now)
    origin = schedule_origin(driver, anchor, now)
    if origin is None:
        return FixReport(anchor, rest, [], unknown)
    swaps = suggest_swaps(rest, origin, scanner.upcoming, window, reserved)
    return FixReport(anchor, rest, swaps, unknown)


def fix_text(driver: DriverLocation, window: TimeWindow, report: FixReport) -> str:
    head = f"🛠 <b>Проверка расписания {escape(driver.name)}</b> ({escape(driver.vehicle)}) ⏰ {window}"
    parts = [head]
    if report.anchor is not None:
        parts.append("🚕 Сейчас в пути: " + trip_line(report.anchor))
    if not report.schedule:
        parts.append("Дальше назначенных трипов нет — используй /driver для подбора.")
        return "\n\n".join(parts)
    lines = []
    swapped = {s.old.id for s in report.swaps}
    for t in report.schedule:
        mark = "❌" if t.id in swapped else ("✅" if window.contains(t) else "⏸")
        lines.append(f"{mark} {trip_line(t)}")
    parts.append("<b>Расписание</b> (✅ оставить · ❌ заменить · ⏸ вне окна):\n" + "\n".join(lines))
    if not report.swaps:
        parts.append("Замен лучше нет — расписание оптимально относительно биржи.")
    for i, s in enumerate(report.swaps, 1):
        n = len(s.new.trips)
        label = GROUP_LABEL.get(n, f"🔗 МУЛЬТИ ×{n} ")
        new_lines = "\n".join("   " + trip_line(t) for t in s.new.trips)
        parts.append(
            f"<b>{i}. Убрать</b> {escape(s.old.trip_id)} (${s.old.pay:.2f})\n"
            f"<b>Взять</b> {label}${s.new.pay:.2f} — выгода ~${s.gain:.2f} с учётом порожняка\n{new_lines}"
        )
    if report.unknown:
        parts.append("Нет данных в sentry (не учтены): " + ", ".join(escape(x) for x in report.unknown))
    return "\n\n".join(parts)


def plan_text(driver: DriverLocation, window: TimeWindow, plan: Plan, title: str = "🚗 План") -> str:
    where = (
        f"локация от {driver.updated_at:%H:%M}" if driver.updated_at else "время локации неизвестно"
    )
    head = f"{title} для <b>{escape(driver.name)}</b> ({escape(driver.vehicle)}) ⏰ {window}\n📍 {where}"
    if plan.after is not None:
        a = plan.after
        head += (f"\n🏁 Старт после назначенного {escape(a.trip_id)}: DO "
                 f"{(a.dropoff_at or a.pickup_at)[11:16]}, {escape(a.dropoff_address)}")
    elif driver.point is None:
        return f"{head}\n\nУ водителя нет локации в ASM и назначенных трипов — не от чего строить маршрут."
    if not plan.legs:
        return f"{head}\n\nПодходящих трипов на бирже сейчас нет. Слежу и пришлю, когда появятся."
    parts = [head, (
        f"Итого <b>${plan.pay:.2f}</b>, трипов: {len(plan.trip_ids)} · "
        f"занят ~{plan.busy_minutes / 60:.1f} ч · <b>${plan.per_hour:.0f}/ч</b> "
        f"(смена 10 ч в таком темпе ≈ ${plan.per_hour * 10:.0f}, цель ${DAY_TARGET:.0f}+)"
    )]
    for i, leg in enumerate(plan.legs, 1):
        n = len(leg.block.trips)
        label = GROUP_LABEL.get(n, f"🔗 МУЛЬТИ ×{n} ")
        wait = f", ожидание {round(leg.wait_minutes)} мин" if leg.wait_minutes >= 5 else ""
        lines = "\n".join("   " + trip_line(t) for t in leg.block.trips)
        parts.append(
            f"<b>{i}.</b> {label}${leg.block.pay:.2f} · порожняком ~{round(leg.deadhead_minutes)} мин{wait}\n{lines}"
        )
    return "\n\n".join(parts)


def plan_route_link(driver: DriverLocation, plan: Plan) -> str | None:
    """Ссылка Google Maps: локация водителя → все pickup-ы и drop-off-ы блоков по порядку."""
    origin = plan.after.dropoff if plan.after else driver.point
    if origin is None or not plan.legs:
        return None
    points = [origin]
    for leg in plan.legs:
        points += [t.pickup for t in leg.block.trips] + [t.dropoff for t in leg.block.trips]
    # Google Maps принимает ограниченное число точек.
    return maps_link(*points[:10])


@dataclass
class FindReport:
    anchor: Trip | None
    gaps: list[Gap]
    unknown: list[str]


async def build_find(
    driver: DriverLocation,
    window: TimeWindow,
    scanner: Scanner,
    asm: AsmClient,
    provider_id: int,
    reserved: set[int],
) -> FindReport:
    """Трипы биржи в свободные промежутки водителя: от локации/трипа в пути и от DO назначенных."""
    now = now_ny()
    anchor, rest, unknown = await driver_schedule(driver, scanner, asm, provider_id, now)
    origin = schedule_origin(driver, anchor, now)
    if origin is None:
        return FindReport(anchor, [], unknown)
    gaps = find_in_gaps(origin, anchor, rest, scanner.upcoming, window, reserved, plan_start(window, now))
    return FindReport(anchor, gaps, unknown)


def _gap_title(gap: Gap) -> str:
    start = f"{gap.start.at:%H:%M}"
    if gap.after is None:
        frm = f"от текущей локации ({start})"
    else:
        frm = f"после DO {escape(gap.after.trip_id)} (~{start})"
    to = f"до PU {escape(gap.until.trip_id)} в {gap.until.pickup_at[11:16]}" if gap.until else "и дальше"
    return f"🕳 <b>{frm} {to}</b>"


def find_text(driver: DriverLocation, window: TimeWindow, report: FindReport) -> str:
    head = f"🔎 <b>Что взять {escape(driver.name)}</b> ({escape(driver.vehicle)}) ⏰ {window}"
    parts = [head]
    if report.anchor is not None:
        parts.append("🚕 Сейчас в пути: " + trip_line(report.anchor))
    if not report.gaps:
        parts.append("У водителя нет локации в ASM и трипа в пути — не от чего искать."
                     if report.anchor is None and driver.point is None
                     else "Свободных промежутков в окне нет.")
    for gap in report.gaps:
        lines = [_gap_title(gap)]
        if not gap.plan.legs:
            lines.append("   ничего подходящего на бирже")
        for leg in gap.plan.legs:
            n = len(leg.block.trips)
            label = GROUP_LABEL.get(n, f"🔗 МУЛЬТИ ×{n} ")
            wait = f", ожидание {round(leg.wait_minutes)} мин" if leg.wait_minutes >= 5 else ""
            lines.append(f"• {label}${leg.block.pay:.2f} · порожняком ~{round(leg.deadhead_minutes)} мин{wait}")
            lines += ["   " + trip_line(t) for t in leg.block.trips]
        if gap.plan.legs:
            lines.append(f"   итого ${gap.plan.pay:.2f} · ${gap.plan.per_hour:.0f}/ч")
        parts.append("\n".join(lines))
    if report.unknown:
        parts.append("Нет данных в sentry (не учтены): " + ", ".join(escape(x) for x in report.unknown))
    return "\n\n".join(parts)
