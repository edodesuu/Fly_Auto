"""Подбор цепочки трипов под водителя: от его точки, в окне времени, с упором на группы.

Блок — одиночный трип или группа (дабл/трипл/мульти). Цепочка строится жадно:
из текущей точки и времени берём блок, до которого водитель успевает доехать, с лучшей
оценкой «доллары за минуту занятости» (порожний пробег + ожидание + сам блок).
Время перегонов и блоков — по модели фактических поездок из архива (bot.travel).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from bot.models import Point, Trip, TripGroup
from bot.scoring import find_groups, haversine_miles
from bot.timefilter import TimeWindow
from bot.travel import block_minutes, drive_minutes

LATE_SLACK_MINUTES = 10  # насколько можно опоздать к pickup
MAX_WAIT_MINUTES = 90  # дольше ждать следующий трип не имеет смысла
MIN_IMPROVEMENT = 1.10  # новый план должен быть лучше на 10%, чтобы предлагать замену


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


@dataclass(frozen=True)
class Stop:
    """Где и когда водитель освобождается / должен быть."""

    point: Point
    at: datetime


@dataclass(frozen=True)
class Block:
    trips: tuple[Trip, ...]
    start_at: datetime  # первый pickup
    start: Point
    end_at: datetime  # последний drop-off по модели фактического времени
    end: Point
    pay: float

    @staticmethod
    def of(trips: tuple[Trip, ...]) -> "Block":
        first = min(trips, key=lambda t: t.pickup_at)
        assert first.pickup
        start_at = _dt(first.pickup_at)
        end_at = start_at + timedelta(minutes=block_minutes(trips))
        end = _last_dropoff(trips)
        return Block(trips, start_at, first.pickup, end_at, end, sum(t.pay for t in trips))

    @property
    def minutes(self) -> float:
        return (self.end_at - self.start_at).total_seconds() / 60


def _last_dropoff(trips: tuple[Trip, ...]) -> Point:
    """Где блок заканчивается: для одиночного — его DO, для группы — DO последнего по пути."""
    if len(trips) == 1:
        assert trips[0].dropoff
        return trips[0].dropoff
    last = max(trips, key=lambda t: t.pickup_at)
    assert last.pickup
    here = last.pickup
    left = [t.dropoff for t in trips if t.dropoff]
    while len(left) > 1:
        left.remove(min(left, key=lambda p: haversine_miles(here, p)))
    return left[0]


@dataclass(frozen=True)
class Leg:
    block: Block
    deadhead_minutes: float  # порожний пробег до первого pickup
    wait_minutes: float

    @property
    def busy_minutes(self) -> float:
        """Порожняк + ожидание + сам блок."""
        return self.deadhead_minutes + self.wait_minutes + self.block.minutes

    @property
    def per_minute(self) -> float:
        return self.block.pay / max(self.busy_minutes, 1)


def reach(here: Point, now: datetime, b: Block, until: Stop | None = None) -> Leg | None:
    """Блок, взятый из точки here в момент now, или None — не успеть, слишком долго ждать
    или после блока не успеть к следующему назначенному трипу until."""
    deadhead = drive_minutes(here, b.start, now)
    arrive = now + timedelta(minutes=deadhead)
    if arrive > b.start_at + timedelta(minutes=LATE_SLACK_MINUTES):
        return None
    wait = max(0.0, (b.start_at - arrive).total_seconds() / 60)
    if wait > MAX_WAIT_MINUTES:
        return None
    if until is not None:
        back = drive_minutes(b.end, until.point, b.end_at)
        if b.end_at + timedelta(minutes=back) > until.at + timedelta(minutes=LATE_SLACK_MINUTES):
            return None
    return Leg(b, deadhead, wait)


@dataclass
class Plan:
    legs: list[Leg] = field(default_factory=list)
    after: Trip | None = None  # последний назначенный трип водителя, от DO которого строили

    @property
    def pay(self) -> float:
        return sum(leg.block.pay for leg in self.legs)

    @property
    def trip_ids(self) -> set[int]:
        return {t.id for leg in self.legs for t in leg.block.trips}

    @property
    def busy_minutes(self) -> float:
        """Порожняк + ожидание + блоки — вся занятость водителя по плану."""
        return sum(leg.busy_minutes for leg in self.legs)

    @property
    def per_hour(self) -> float:
        busy = self.busy_minutes
        return self.pay / busy * 60 if busy else 0.0

    @property
    def score(self) -> float:
        """Оплата минус штраф за порожние минуты — сравнимая оценка двух планов."""
        return self.pay - 0.3 * sum(leg.deadhead_minutes for leg in self.legs)


def build_blocks(trips: list[Trip]) -> list[Block]:
    """Все группы (2+) и все одиночные трипы как кандидаты."""
    usable = [t for t in trips if t.pickup and t.dropoff]
    groups: list[TripGroup] = find_groups(usable, 2)
    return [Block.of(g.trips) for g in groups] + [Block.of((t,)) for t in usable]


def plan_route(
    start: Point,
    start_at: datetime,
    trips: list[Trip],
    window: TimeWindow,
    exclude: frozenset[int] | set[int] = frozenset(),
    until: Stop | None = None,
) -> Plan:
    """Жадная цепочка блоков с pickup внутри окна, начиная из точки start в момент start_at.

    until — следующий назначенный трип: после каждого блока водитель должен успеть к нему.
    """
    pool = [t for t in trips if t.id not in exclude and window.contains(t)]
    blocks = build_blocks(pool)
    plan = Plan()
    used: set[int] = set()
    here, now = start, start_at
    while True:
        best: Leg | None = None
        for b in blocks:
            if any(t.id in used for t in b.trips):
                continue
            leg = reach(here, now, b, until)
            if leg is not None and (best is None or leg.per_minute > best.per_minute):
                best = leg
        if best is None:
            return plan
        leg = best
        plan.legs.append(leg)
        used.update(t.id for t in leg.block.trips)
        here, now = leg.block.end, max(leg.block.end_at, now)


def is_better(new: Plan, old: Plan) -> bool:
    return new.score > old.score * MIN_IMPROVEMENT and new.trip_ids != old.trip_ids
