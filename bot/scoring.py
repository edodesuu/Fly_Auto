"""Поиск групп трипов по одному маршруту (дабл, трипл, мульти) и гео-расчёты."""

import math
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations

from bot.models import Point, Trip, TripGroup

EARTH_RADIUS_MILES = 3958.8


@dataclass(frozen=True)
class GroupRules:
    max_pickup_miles: float = 1.5  # между любыми двумя pickup-ами группы
    max_pickup_minutes: float = 30  # от первого до последнего pickup
    max_dropoff_miles: float = 3  # между любыми двумя drop-off-ами
    max_passengers: int = 4  # мест в обычной машине


def haversine_miles(a: Point, b: Point) -> float:
    """Расстояние по прямой между точками, в милях."""
    d_lat = math.radians(b.lat - a.lat)
    d_lng = math.radians(b.lng - a.lng)
    h = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(a.lat)) * math.cos(math.radians(b.lat)) * math.sin(d_lng / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


def _minutes(t: Trip) -> float:
    return datetime.fromisoformat(t.pickup_at).timestamp() / 60


def _spread(points: list[Point]) -> float:
    return max((haversine_miles(a, b) for a, b in combinations(points, 2)), default=0.0)


def _fits(group: list[Trip], t: Trip, rules: GroupRules) -> bool:
    """Можно ли добавить трип t в группу, не нарушив ни одного порога."""
    assert t.pickup and t.dropoff
    if _minutes(t) - _minutes(group[0]) > rules.max_pickup_minutes:
        return False
    if sum(x.passengers for x in group) + t.passengers > rules.max_passengers:
        return False
    return all(
        x.pickup and x.dropoff
        and haversine_miles(x.pickup, t.pickup) <= rules.max_pickup_miles
        and haversine_miles(x.dropoff, t.dropoff) <= rules.max_dropoff_miles
        for x in group
    )


def _make_group(trips: list[Trip]) -> TripGroup:
    ordered = tuple(sorted(trips, key=_minutes))
    return TripGroup(
        trips=ordered,
        pickup_spread_miles=_spread([t.pickup for t in ordered if t.pickup]),
        span_minutes=_minutes(ordered[-1]) - _minutes(ordered[0]),
        dropoff_spread_miles=_spread([t.dropoff for t in ordered if t.dropoff]),
    )


def find_groups(
    trips: list[Trip],
    min_size: int,
    max_size: int | None = None,
    rules: GroupRules = GroupRules(),
) -> list[TripGroup]:
    """Группы из min_size..max_size трипов, которые везутся одной машиной.

    Для каждого трипа-якоря жадно добирает подходящие трипы по времени, затем выбирает
    непересекающиеся группы: сначала крупнее, при равенстве — дороже. Каждый трип максимум
    в одной группе. Результат — по времени первого pickup.
    """
    usable = sorted((t for t in trips if t.pickup and t.dropoff), key=_minutes)
    limit = max_size or len(usable)
    candidates: list[TripGroup] = []
    for i, anchor in enumerate(usable):
        group = [anchor]
        for t in usable[i + 1 :]:
            if len(group) >= limit:
                break
            if _minutes(t) - _minutes(anchor) > rules.max_pickup_minutes:
                break
            if _fits(group, t, rules):
                group.append(t)
        if len(group) >= min_size:
            candidates.append(_make_group(group))

    candidates.sort(key=lambda g: (len(g.trips), g.total_pay), reverse=True)
    used: set[int] = set()
    result: list[TripGroup] = []
    for g in candidates:
        if any(t.id in used for t in g.trips):
            continue
        used.update(t.id for t in g.trips)
        result.append(g)
    return sorted(result, key=lambda g: g.first.pickup_at)


def find_doubles(trips: list[Trip], rules: GroupRules = GroupRules()) -> list[TripGroup]:
    return find_groups(trips, 2, 2, rules)


def maps_link(*points: Point | None) -> str:
    """Ссылка на маршрут Google Maps через точки по порядку."""
    return "https://www.google.com/maps/dir/" + "/".join(
        f"{p.lat},{p.lng}" for p in points if p is not None
    )
