"""Подбор цепочки трипов под водителя: от его точки, в окне времени, с упором на группы.

Блок — одиночный трип или группа (дабл/трипл/мульти). Цепочка строится жадно:
из текущей точки и времени берём блок, до которого водитель успевает доехать, с лучшей
оценкой «доллары за минуту занятости» (порожний пробег + сам блок), с бонусом за группы.
Расстояния по прямой с поправкой на город — без платных API пробок.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from bot.models import Point, Trip, TripGroup
from bot.scoring import find_groups, haversine_miles
from bot.timefilter import TimeWindow

ROAD_FACTOR = 1.3  # дорога длиннее прямой
CITY_MPH = 15  # средняя скорость по Нью-Йорку
MINUTES_PER_MILE_FALLBACK = 4  # если у трипа нет DO-времени
LATE_SLACK_MINUTES = 10  # насколько можно опоздать к pickup
MAX_WAIT_MINUTES = 90  # дольше ждать следующий трип не имеет смысла
GROUP_BONUS = {1: 1.0, 2: 1.25, 3: 1.4}  # 4+ — как 3
MIN_IMPROVEMENT = 1.10  # новый план должен быть лучше на 10%, чтобы предлагать замену


def drive_minutes(a: Point, b: Point) -> float:
    return haversine_miles(a, b) * ROAD_FACTOR / CITY_MPH * 60


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


@dataclass(frozen=True)
class Block:
    trips: tuple[Trip, ...]
    start_at: datetime  # первый pickup
    start: Point
    end_at: datetime  # последний drop-off
    end: Point
    pay: float

    @staticmethod
    def of(trips: tuple[Trip, ...]) -> "Block":
        first = min(trips, key=lambda t: t.pickup_at)
        ends = [_trip_end(t) for t in trips]
        end_at, end = max(ends, key=lambda e: e[0])
        assert first.pickup
        return Block(trips, _dt(first.pickup_at), first.pickup, end_at, end, sum(t.pay for t in trips))


def _trip_end(t: Trip) -> tuple[datetime, Point]:
    assert t.dropoff
    if t.dropoff_at:
        return _dt(t.dropoff_at), t.dropoff
    return _dt(t.pickup_at) + timedelta(minutes=t.mileage * MINUTES_PER_MILE_FALLBACK), t.dropoff


@dataclass(frozen=True)
class Leg:
    block: Block
    deadhead_minutes: float  # порожний пробег до первого pickup
    wait_minutes: float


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
) -> Plan:
    """Жадная цепочка блоков с pickup внутри окна, начиная из точки start в момент start_at."""
    pool = [t for t in trips if t.id not in exclude and window.contains(t)]
    blocks = build_blocks(pool)
    plan = Plan()
    used: set[int] = set()
    here, now = start, start_at
    while True:
        best: tuple[float, Leg] | None = None
        for b in blocks:
            if any(t.id in used for t in b.trips):
                continue
            deadhead = drive_minutes(here, b.start)
            arrive = now + timedelta(minutes=deadhead)
            if arrive > b.start_at + timedelta(minutes=LATE_SLACK_MINUTES):
                continue
            wait = max(0.0, (b.start_at - arrive).total_seconds() / 60)
            if wait > MAX_WAIT_MINUTES:
                continue
            busy = deadhead + wait + (b.end_at - b.start_at).total_seconds() / 60
            value = b.pay / max(busy, 1) * GROUP_BONUS.get(len(b.trips), GROUP_BONUS[3])
            if best is None or value > best[0]:
                best = (value, Leg(b, deadhead, wait))
        if best is None:
            return plan
        leg = best[1]
        plan.legs.append(leg)
        used.update(t.id for t in leg.block.trips)
        here, now = leg.block.end, max(leg.block.end_at, now)


def is_better(new: Plan, old: Plan) -> bool:
    return new.score > old.score * MIN_IMPROVEMENT and new.trip_ids != old.trip_ids
