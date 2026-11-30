"""Фактическое время в пути по Нью-Йорку — модель из архива трипов компании.

Таблицы медиан «час × дистанция» строит scripts/build_travel_model.py из реальных отметок
PU/DO водителей (только одиночные трипы, без даблов). Две таблицы:
- по дорожным милям трипа (как в sentry) — время самой поездки с пассажиром;
- по прямой между точками — время порожнего перегона между трипами.
Плюс поправка на пару районов (Бруклин медленнее, Квинс быстрее) и ожидание пассажира на pickup.
"""

import json
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from bot.models import Point, Trip
from bot.scoring import haversine_miles

MODEL_PATH = Path(__file__).with_name("travel_model.json")
DROPOFF_MINUTES = 2  # высадка: остановка, помощь пассажиру
FALLBACK_MINUTES_PER_MILE = 5.6  # медиана архива, если таблица пуста

_model: dict[str, Any] | None = None


def set_model(model: dict[str, Any] | None) -> None:
    """Подменяет модель (сборка модели и тесты); None — снова читать travel_model.json."""
    global _model
    _model = model
    _points.cache_clear()


def _get() -> dict[str, Any]:
    global _model
    if _model is None:
        _model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    return _model


@cache
def _points(kind: str, hour: int) -> tuple[tuple[float, float], ...]:
    """Опорные точки (дистанция, минуты) для часа; пустой час берёт ближайший заполненный."""
    model = _get()
    centers = model[f"{kind}_centers"]
    for shift in range(13):
        for h in ((hour + shift) % 24, (hour - shift) % 24):
            row = model[kind].get(str(h), [])
            pts = tuple((c, v) for c, v in zip(centers, row) if v is not None)
            if len(pts) >= 2:
                return pts
    return ()


def _interpolate(points: tuple[tuple[float, float], ...], dist: float) -> float:
    if not points:
        return dist * FALLBACK_MINUTES_PER_MILE
    if dist <= points[0][0]:
        return points[0][1] * dist / points[0][0]
    for (d0, m0), (d1, m1) in zip(points, points[1:]):
        if dist <= d1:
            return m0 + (m1 - m0) * (dist - d0) / (d1 - d0)
    d_last, m_last = points[-1]
    return m_last * dist / d_last


def ride_minutes_by_road(miles: float, hour: int) -> float:
    """Медианное время поездки на miles дорожных миль, начатой в hour, без поправки на районы."""
    return _interpolate(_points("road", hour), miles)


def _county_factor(pickup_county: str, dropoff_county: str) -> float:
    return float(_get().get("county_factor", {}).get(f"{pickup_county}|{dropoff_county}", 1.0))


def ride_minutes(t: Trip) -> float:
    """Ожидаемое время поездки PU→DO по факту прошлых лет (а не по плану брокера)."""
    hour = datetime.fromisoformat(t.pickup_at).hour
    return ride_minutes_by_road(t.mileage, hour) * _county_factor(t.pickup_county, t.dropoff_county)


def pickup_wait_minutes() -> float:
    """Типичное ожидание пассажира от прибытия на pickup до посадки."""
    return float(_get().get("pickup_wait_minutes", 5.0))


def busy_minutes(t: Trip) -> float:
    """Сколько водитель занят одиночным трипом: ожидание + поездка + высадка."""
    return pickup_wait_minutes() + ride_minutes(t) + DROPOFF_MINUTES


def drive_minutes(a: Point, b: Point, at: datetime | None = None) -> float:
    """Время перегона из a в b по прямой дистанции (час at, по умолчанию полдень)."""
    hour = at.hour if at else 12
    return _interpolate(_points("straight", hour), haversine_miles(a, b))


def block_minutes(trips: tuple[Trip, ...]) -> float:
    """Занятость водителя блоком: от первого pickup до последнего drop-off.

    Одиночный трип — busy_minutes. Группа: pickup-ы по плановому времени (раньше срока
    пассажира не посадить), затем drop-off-ы от ближайшего к текущей точке.
    """
    if len(trips) == 1:
        return busy_minutes(trips[0])
    ordered = sorted(trips, key=lambda t: t.pickup_at)
    start = datetime.fromisoformat(ordered[0].pickup_at)
    wait = pickup_wait_minutes()
    elapsed = wait
    here = ordered[0].pickup
    for t in ordered[1:]:
        assert here and t.pickup
        arrive = elapsed + drive_minutes(here, t.pickup, start)
        scheduled = (datetime.fromisoformat(t.pickup_at) - start).total_seconds() / 60
        elapsed = max(arrive, scheduled) + wait
        here = t.pickup
    left = [t.dropoff for t in ordered if t.dropoff]
    while left and here:
        nearest = min(left, key=lambda p: haversine_miles(here, p))
        elapsed += drive_minutes(here, nearest, start) + DROPOFF_MINUTES
        left.remove(nearest)
        here = nearest
    return elapsed
