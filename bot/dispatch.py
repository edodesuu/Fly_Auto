"""Связка ASM (локации водителей) + биржа (трипы) + планировщик: план и его пересчёт."""

from datetime import datetime
from html import escape

from bot.asm import DriverLocation
from bot.formatting import trip_line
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


def plan_for(
    driver: DriverLocation, window: TimeWindow, scanner: Scanner, reserved: set[int]
) -> Plan:
    if driver.point is None:
        return Plan()
    return plan_route(driver.point, plan_start(window, now_ny()), scanner.upcoming, window, reserved)


def plan_text(driver: DriverLocation, window: TimeWindow, plan: Plan, title: str = "🚗 План") -> str:
    where = (
        f"локация от {driver.updated_at:%H:%M}" if driver.updated_at else "время локации неизвестно"
    )
    head = f"{title} для <b>{escape(driver.name)}</b> ({escape(driver.vehicle)}) ⏰ {window}\n📍 {where}"
    if driver.point is None:
        return f"{head}\n\nУ водителя нет локации в ASM — не от чего строить маршрут."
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
    if driver.point is None or not plan.legs:
        return None
    points = [driver.point]
    for leg in plan.legs:
        points += [t.pickup for t in leg.block.trips] + [t.dropoff for t in leg.block.trips]
    # Google Maps принимает ограниченное число точек.
    return maps_link(*points[:10])
