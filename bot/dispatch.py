"""Связка ASM (локации водителей) + биржа (трипы) + планировщик: план и его пересчёт."""

from datetime import datetime
from html import escape

from bot.asm import Assignment, AsmClient, DriverLocation
from bot.formatting import trip_line
from bot.models import Point, Trip
from bot.planner import Plan, plan_route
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
    parts = [head, f"Итого <b>${plan.pay:.2f}</b>, трипов: {len(plan.trip_ids)}"]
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
