"""Состояние сканера биржи: последние трипы и какие из них уже видели."""

import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from bot.counties import ANY, matches
from bot.models import Trip, TripGroup
from bot.rules import is_big, is_good, rank_key
from bot.scoring import find_groups
from bot.sentry import SentryClient
from bot.timefilter import TimeWindow, by_time, in_window

NY = ZoneInfo("America/New_York")
OWN_CACHE_SECONDS = 60


@dataclass
class ScanResult:
    total: int
    upcoming: list[Trip]
    fresh: list[Trip]
    new_groups: list[TripGroup]  # новые триплы и мульти (3+ трипа)
    first_run: bool


@dataclass
class Scanner:
    client: SentryClient
    seen: set[int] = field(default_factory=set)
    upcoming: list[Trip] = field(default_factory=list)
    last_scan_at: datetime | None = None
    scans: int = 0
    _own: tuple[tuple[int, date] | None, float, list[Trip]] = (None, 0.0, [])

    async def own_trips(
        self, provider_id: int, *, refresh: bool = False, day: date | None = None,
    ) -> list[Trip]:
        """Трипы, уже взятые компанией на сегодня–завтра; кэш OWN_CACHE_SECONDS."""
        day = day or datetime.now(NY).date()
        key = (provider_id, day)
        cache_key, fetched_at, cached = self._own
        if not refresh and cache_key == key and time.monotonic() - fetched_at < OWN_CACHE_SECONDS:
            return cached
        trips = await self.client.fetch_own_trips(
            provider_id, day.isoformat(), (day + timedelta(days=1)).isoformat()
        )
        self._own = (key, time.monotonic(), trips)
        return trips

    async def scan(self, *, include_groups: bool = True) -> ScanResult:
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
        new_groups = [
            g for g in find_groups(upcoming, 3)
            if any(t.id in fresh_ids for t in g.trips)
        ] if include_groups else []
        first_run = self.scans == 0
        self.upcoming = upcoming
        self.last_scan_at = now
        self.scans += 1
        return ScanResult(len(trips), upcoming, fresh, new_groups, first_run)

    def top_good(
        self, n: int, pickup: str = ANY, dropoff: str = ANY, window: TimeWindow | None = None
    ) -> list[Trip]:
        """N лучших по $/час хороших трипов маршрута и окна, выданные по времени pickup."""
        found = [
            t for t in self.upcoming
            if is_good(t) and in_window(t, window)
            and matches(t.pickup_county, pickup) and matches(t.dropoff_county, dropoff)
        ]
        return by_time(sorted(found, key=rank_key, reverse=True)[:n])

    def big(self, window: TimeWindow | None = None) -> list[Trip]:
        """Трипы от $50 в окне, по времени pickup."""
        return by_time([t for t in self.upcoming if is_big(t) and in_window(t, window)])

    def groups(
        self,
        min_size: int,
        max_size: int | None,
        pickup: str = ANY,
        dropoff: str = ANY,
        window: TimeWindow | None = None,
    ) -> list[TripGroup]:
        """Группы трипов по одному маршруту среди трипов района и окна, по времени первого pickup.

        Фильтр применяется до поиска: каждый трип группы едет pickup→dropoff нужных районов.
        """
        pool = [
            t for t in self.upcoming
            if in_window(t, window)
            and matches(t.pickup_county, pickup) and matches(t.dropoff_county, dropoff)
        ]
        return find_groups(pool, min_size, max_size)


def groups_in_window(groups: list[TripGroup], window: TimeWindow | None) -> list[TripGroup]:
    found = [g for g in groups if all(in_window(t, window) for t in g.trips)]
    return sorted(found, key=lambda g: g.first.pickup_at)
