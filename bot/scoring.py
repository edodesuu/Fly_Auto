"""Поиск дабл трипов и гео-расчёты."""

import math
from dataclasses import dataclass
from datetime import datetime

from bot.models import DoubleTrip, Point, Trip

EARTH_RADIUS_MILES = 3958.8


@dataclass(frozen=True)
class DoubleRules:
    max_pickup_miles: float = 1.5
    max_pickup_minutes: float = 30
    max_dropoff_miles: float = 3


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


def find_doubles(trips: list[Trip], rules: DoubleRules = DoubleRules()) -> list[DoubleTrip]:
    """Пары с близкими pickup по месту и времени и близкими drop-off.

    Каждый трип попадает максимум в одну пару — самую дорогую из доступных.
    """
    usable = sorted((t for t in trips if t.pickup and t.dropoff), key=_minutes)
    candidates: list[DoubleTrip] = []
    for i, a in enumerate(usable):
        for b in usable[i + 1 :]:
            gap_min = _minutes(b) - _minutes(a)
            if gap_min > rules.max_pickup_minutes:
                break
            assert a.pickup and b.pickup and a.dropoff and b.dropoff
            pick_gap = haversine_miles(a.pickup, b.pickup)
            if pick_gap > rules.max_pickup_miles:
                continue
            drop_gap = haversine_miles(a.dropoff, b.dropoff)
            if drop_gap > rules.max_dropoff_miles:
                continue
            candidates.append(DoubleTrip(a, b, pick_gap, gap_min, drop_gap))

    candidates.sort(key=lambda d: d.total_pay, reverse=True)
    used: set[int] = set()
    result: list[DoubleTrip] = []
    for d in candidates:
        if d.first.id in used or d.second.id in used:
            continue
        used.update((d.first.id, d.second.id))
        result.append(d)
    return result


def maps_link(*points: Point | None) -> str:
    """Ссылка на маршрут Google Maps через точки по порядку."""
    return "https://www.google.com/maps/dir/" + "/".join(
        f"{p.lat},{p.lng}" for p in points if p is not None
    )
