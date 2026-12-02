"""/fix: какие назначенные водителю трипы выгодно заменить трипами с биржи.

Расписание водителя — цепочка его трипов по времени. Трип в пути (PU) не трогаем — это якорь.
Каждый следующий трип в окне сравниваем с блоками биржи (одиночные и группы), которые
влезают в тот же «слот»: водитель успевает к ним от конца предыдущего трипа и после них
успевает к pickup следующего. Ценность слота = оплата минус штраф за порожние минуты
до и после. Замену предлагаем, если выигрыш заметный и блок начинается не дальше
MAX_SHIFT_MINUTES от убираемого трипа — менять можно только трип на трип того же времени.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from bot.models import Trip
from bot.planner import LATE_SLACK_MINUTES, Block, Stop, build_blocks
from bot.timefilter import TimeWindow
from bot.travel import busy_minutes, drive_minutes

DEADHEAD_PENALTY = 0.3  # $ за порожнюю минуту — как в Plan.score
MIN_GAIN_DOLLARS = 5.0
MIN_GAIN_SHARE = 0.10
MAX_SHIFT_MINUTES = 45  # замена должна начинаться почти тогда же, когда убираемый трип


@dataclass(frozen=True)
class Swap:
    old: Trip
    new: Block
    old_value: float
    new_value: float

    @property
    def gain(self) -> float:
        return self.new_value - self.old_value


def trip_end(t: Trip) -> Stop:
    """Когда водитель освободится: плановый pickup + фактическая по архиву длительность."""
    assert t.dropoff
    at = datetime.fromisoformat(t.pickup_at) + timedelta(minutes=busy_minutes(t))
    return Stop(t.dropoff, at)


def trip_start(t: Trip) -> Stop:
    """Где и когда водитель должен забрать пассажира."""
    assert t.pickup
    return Stop(t.pickup, datetime.fromisoformat(t.pickup_at))


def _slot_value(pay: float, prev: Stop, start: Stop, end: Stop, nxt: Stop | None) -> float | None:
    """Ценность блока в слоте или None, если по времени не влезает."""
    to_start = drive_minutes(prev.point, start.point, prev.at)
    if prev.at + timedelta(minutes=to_start) > start.at + timedelta(minutes=LATE_SLACK_MINUTES):
        return None
    after = 0.0
    if nxt is not None:
        after = drive_minutes(end.point, nxt.point, end.at)
        if end.at + timedelta(minutes=after) > nxt.at + timedelta(minutes=LATE_SLACK_MINUTES):
            return None
    return pay - DEADHEAD_PENALTY * (to_start + after)


def suggest_swaps(
    schedule: list[Trip],
    origin: Stop,
    market: list[Trip],
    window: TimeWindow,
    reserved: set[int],
) -> list[Swap]:
    """Замены для трипов schedule (по времени, без якоря) с pickup в окне.

    origin — откуда водитель стартует перед первым трипом schedule (конец якоря или локация).
    Каждый трип биржи предлагается не больше одного раза.
    """
    trips = [t for t in schedule if t.pickup and t.dropoff]
    pool = [t for t in market if t.id not in reserved and window.contains(t)]
    blocks = build_blocks(pool)
    used: set[int] = set()
    swaps: list[Swap] = []
    for i, old in enumerate(trips):
        if not window.contains(old):
            continue
        prev = origin if i == 0 else trip_end(trips[i - 1])
        nxt = trip_start(trips[i + 1]) if i + 1 < len(trips) else None
        old_value = _slot_value(old.pay, prev, trip_start(old), trip_end(old), nxt)
        if old_value is None:
            old_value = old.pay - DEADHEAD_PENALTY * drive_minutes(prev.point, trip_start(old).point, prev.at)
        best: Swap | None = None
        for b in blocks:
            if any(t.id in used for t in b.trips):
                continue
            if abs(b.start_at - trip_start(old).at) > timedelta(minutes=MAX_SHIFT_MINUTES):
                continue
            value = _slot_value(b.pay, prev, Stop(b.start, b.start_at), Stop(b.end, b.end_at), nxt)
            if value is None:
                continue
            if value - old_value < max(MIN_GAIN_DOLLARS, MIN_GAIN_SHARE * abs(old_value)):
                continue
            if best is None or value > best.new_value:
                best = Swap(old, b, old_value, value)
        if best is not None:
            used.update(t.id for t in best.new.trips)
            swaps.append(best)
    return swaps
