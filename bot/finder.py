"""/find: какие трипы биржи взять водителю в свободное время его расписания.

Свободное время — промежутки: от текущей точки (локация машины или DO трипа в пути) до pickup
следующего назначенного трипа, между назначенными трипами и после DO последнего. В каждый
промежуток планировщик подбирает цепочку блоков, после которой водитель успевает
к следующему назначенному трипу. Один трип биржи предлагается только в один промежуток.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from bot.fixer import trip_end, trip_start
from bot.models import Trip
from bot.planner import Plan, Stop, plan_route
from bot.timefilter import TimeWindow

MIN_GAP_MINUTES = 30  # в окно короче не влезет ни один трип с подъездом


@dataclass
class Gap:
    """Свободный промежуток расписания и план на него."""

    start: Stop
    after: Trip | None  # назначенный трип, после DO которого промежуток; None — от локации
    until: Trip | None  # следующий назначенный трип; None — дальше свободно
    plan: Plan


def find_in_gaps(
    origin: Stop,
    after: Trip | None,
    booked: list[Trip],
    market: list[Trip],
    window: TimeWindow,
    reserved: set[int],
    start_at: datetime,
) -> list[Gap]:
    """Планы на все промежутки расписания booked (по времени) начиная с origin.

    start_at — не раньше этого момента (начало окна или «сейчас»).
    """
    gaps: list[Gap] = []
    taken = set(reserved)
    here = Stop(origin.point, max(origin.at, start_at))
    prev = after
    for t in [x for x in booked if x.pickup and x.dropoff] + [None]:
        until = trip_start(t) if t is not None else None
        if until is None or until.at - here.at >= timedelta(minutes=MIN_GAP_MINUTES):
            plan = plan_route(here.point, here.at, market, window, taken, until)
            taken |= plan.trip_ids
            gaps.append(Gap(here, prev, t, plan))
        if t is not None:
            end = trip_end(t)
            here = Stop(end.point, max(end.at, here.at))
            prev = t
    return gaps
