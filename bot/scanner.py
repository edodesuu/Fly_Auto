"""Состояние сканера биржи: последние трипы и какие из них уже видели."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot.counties import ANY, matches
from bot.models import DoubleTrip, Trip
from bot.rules import is_big, is_good, rank_key
from bot.scoring import find_doubles
from bot.sentry import SentryClient

NY = ZoneInfo("America/New_York")


@dataclass
class ScanResult:
    total: int
    upcoming: list[Trip]
    fresh: list[Trip]
    new_doubles: list[DoubleTrip]
    first_run: bool


@dataclass
class Scanner:
    client: SentryClient
    seen: set[int] = field(default_factory=set)
    upcoming: list[Trip] = field(default_factory=list)
    last_scan_at: datetime | None = None
    scans: int = 0

    async def scan(self) -> ScanResult:
        now = datetime.now(NY)
        trips = await self.client.fetch_marketplace(
            now.date().isoformat(), (now + timedelta(days=1)).date().isoformat()
        )
        # Время в sentry — нью-йоркское строкой; прошедшие трипы отбрасываем.
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        upcoming = [t for t in trips if t.pickup_at >= now_str]
        fresh = [t for t in upcoming if t.id not in self.seen]
        self.seen.update(t.id for t in fresh)
        fresh_ids = {t.id for t in fresh}
        new_doubles = [
            d for d in find_doubles(upcoming)
            if d.first.id in fresh_ids or d.second.id in fresh_ids
        ]
        first_run = self.scans == 0
        self.upcoming = upcoming
        self.last_scan_at = now
        self.scans += 1
        return ScanResult(len(trips), upcoming, fresh, new_doubles, first_run)

    def top_good(self, n: int, pickup: str = ANY, dropoff: str = ANY) -> list[Trip]:
        """Хорошие по правилам трипы маршрута pickup→dropoff, лучшие по $/час."""
        found = [
            t for t in self.upcoming
            if is_good(t) and matches(t.pickup_county, pickup) and matches(t.dropoff_county, dropoff)
        ]
        return sorted(found, key=rank_key, reverse=True)[:n]

    def big(self) -> list[Trip]:
        """Трипы от $50, самые дорогие сверху."""
        return sorted((t for t in self.upcoming if is_big(t)), key=lambda t: t.pay, reverse=True)

    def doubles(self) -> list[DoubleTrip]:
        return find_doubles(self.upcoming)
