"""Модели трипов биржи sentry."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Point:
    lat: float
    lng: float


@dataclass(frozen=True)
class Trip:
    id: int
    trip_id: str
    pickup_at: str  # "YYYY-MM-DD HH:MM:SS", нью-йоркское время
    pickup_county: str
    dropoff_county: str
    pickup_address: str
    dropoff_address: str
    pickup: Point | None
    dropoff: Point | None
    mileage: float
    pay: float
    passengers: int
    service_level: str
    dropoff_at: str | None = None  # плановое время DO, тот же формат
    latest_pickup_at: str | None = None

    @property
    def pickup_deadline(self) -> datetime:
        scheduled = datetime.fromisoformat(self.pickup_at)
        if self.latest_pickup_at:
            try:
                latest = datetime.fromisoformat(self.latest_pickup_at)
                if latest.tzinfo == scheduled.tzinfo and latest >= scheduled:
                    return latest
            except ValueError:
                pass
        return scheduled

    @property
    def pay_per_mile(self) -> float:
        return self.pay / self.mileage if self.mileage > 0 else 0.0

    @property
    def duration_minutes(self) -> float | None:
        """Плановое (брокерское) время PU→DO, реальное — bot.travel; None, если DO не задан или раньше PU."""
        if not self.dropoff_at:
            return None
        delta = datetime.fromisoformat(self.dropoff_at) - datetime.fromisoformat(self.pickup_at)
        minutes = delta.total_seconds() / 60
        return minutes if minutes > 0 else None

    @property
    def wheelchair(self) -> bool:
        """Нужна машина с подъёмником: WAV, ABWC (Ambulette Wheelchair) и т.п."""
        code = self.service_level.upper()
        return code.startswith("WAV") or "WC" in code or "WHEEL" in code


@dataclass(frozen=True)
class TripGroup:
    """Несколько трипов, которые одна машина везёт вместе: близкие pickup-ы и drop-off-ы."""

    trips: tuple[Trip, ...]  # по времени pickup
    pickup_spread_miles: float  # самая большая дистанция между pickup-ами
    span_minutes: float  # от первого до последнего pickup
    dropoff_spread_miles: float

    @property
    def first(self) -> Trip:
        return self.trips[0]

    @property
    def total_pay(self) -> float:
        return sum(t.pay for t in self.trips)

    @property
    def passengers(self) -> int:
        return sum(t.passengers for t in self.trips)


def _point(location: dict[str, Any]) -> Point | None:
    c = location.get("coordinates")
    return Point(float(c["lat"]), float(c["lng"])) if c else None


def _address(location: dict[str, Any]) -> str:
    parts = [location.get("street_address"), location.get("city")]
    return ", ".join(p for p in parts if p)


def parse_trip(raw: dict[str, Any]) -> Trip:
    """Разбирает трип из ответа /rest/marketplace/trips.json."""
    leg = raw["leg"]
    pick = leg["pick_up"]["location"]
    drop = leg["drop_off"]["location"]
    prices = raw.get("prices") or {}
    return Trip(
        id=int(raw["id"]),
        trip_id=str(raw["trip_id"]),
        pickup_at=str(raw["scheduled_pick_up_timestamp"]),
        pickup_county=(pick.get("county") or {}).get("name", "?"),
        dropoff_county=(drop.get("county") or {}).get("name", "?"),
        pickup_address=_address(pick),
        dropoff_address=_address(drop),
        pickup=_point(pick),
        dropoff=_point(drop),
        mileage=float(leg.get("mileage") or 0),
        pay=float(prices.get("delivery_cost") or 0),
        passengers=int(leg.get("passenger_count") or 1),
        service_level=(leg.get("service_level") or {}).get("code", ""),
        dropoff_at=raw.get("scheduled_drop_off_timestamp") or None,
        latest_pickup_at=str(raw.get("latest_pick_up_timestamp") or "") or None,
    )
