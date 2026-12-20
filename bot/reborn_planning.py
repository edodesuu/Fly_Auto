"""Предварительный расчёт предложений по текущему снимку биржи и ASM."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from sqlite3 import Error as SQLiteError

from bot.asm import Assignment, DriverLocation
from bot.timefilter import TimeWindow
from bot.counties import parse_county
from bot.dispatch import now_ny
from bot.fixer import (
    DEADHEAD_PENALTY, MAX_SHIFT_MINUTES, MIN_GAIN_DOLLARS, MIN_GAIN_SHARE, trip_end,
)
from bot.models import Trip
from bot.planner import Block, Stop
from bot.reborn_big import BigQueue
from bot.reborn_history import PreviewHistory, demand_cell, trip_snapshot
from bot.rules import is_good, is_good_group
from bot.scanner import Scanner
from bot.scoring import GroupRules, find_doubles
from bot.travel import drive_minutes, pickup_wait_minutes

log = logging.getLogger(__name__)
RELAX_AFTER = timedelta(minutes=7)
GAP_HORIZON = timedelta(hours=1)
MAX_DEADHEAD = 20
RELAXED_DEADHEAD = 35


def timed_block(block: Block, origin: Stop, shift_end: datetime) -> Block | None:
    """Переносим фактическую задержку каждой подачи на оставшийся маршрут."""
    at, point = origin.at, origin.point
    adjusted = []
    for trip in sorted(block.trips, key=lambda item: item.pickup_at):
        assert trip.pickup is not None
        pickup = datetime.fromisoformat(trip.pickup_at)
        arrival = at + timedelta(minutes=drive_minutes(point, trip.pickup, at))
        actual = max(arrival, pickup)
        if actual > trip.pickup_deadline:
            return None
        adjusted.append(trip if actual == pickup else replace(trip, pickup_at=actual.isoformat(" ")))
        at = actual + timedelta(minutes=pickup_wait_minutes())
        point = trip.pickup
    if tuple(adjusted) != block.trips:
        block = replace(Block.of(tuple(adjusted)), trips=block.trips)
    return block if block.end_at <= shift_end else None


def fits_tail(block: Block, future: list[Trip], end: datetime) -> bool:
    for trip in future:
        following = timed_block(Block.of((trip,)), Stop(block.end, block.end_at), end)
        if following is None:
            return False
        block = following
    return True


def slot_value(block: Block, origin: Stop, next_pickup: Stop | None, shift_end: datetime) -> float | None:
    block = timed_block(block, origin, shift_end)
    if block is None:
        return None
    before = drive_minutes(origin.point, block.start, origin.at)
    after = 0.0
    if next_pickup is not None:
        after = drive_minutes(block.end, next_pickup.point, block.end_at)
        if block.end_at + timedelta(minutes=after) > next_pickup.at:
            return None
    return block.pay - DEADHEAD_PENALTY * (before + after)


def candidate_blocks(trips: list[Trip], doubles: bool, relaxed: bool, capacity: int = 3) -> list[Block]:
    trips = [trip for trip in trips if 0 < trip.passengers <= capacity]
    blocks = [Block.of((trip,)) for trip in trips if relaxed or is_good(trip)]
    if doubles:
        seated = [trip for trip in trips if not trip.wheelchair]
        groups = find_doubles(seated, GroupRules(max_passengers=capacity))
        blocks.extend(Block.of(group.trips) for group in groups if relaxed or is_good_group(group))
    return blocks


@dataclass
class DispatchSnapshot:
    day: date
    shifts: dict[str, TimeWindow]
    assignments: list[Assignment]
    drivers: list[DriverLocation]


class RebornPreview:
    def __init__(self, history: PreviewHistory, *, live_big: bool = False) -> None:
        self.history = history
        self.live_big = live_big
        self.big_queue: BigQueue | None = None
        self.dispatch: DispatchSnapshot | None = None
        self.demand: dict[tuple[int, int, int], int] = {}
        self.no_work_since: dict[str, datetime] = {}
        self.last_proposals: dict[str, tuple[str, ...]] = {}

    async def scan(
        self, scanner: Scanner, provider_id: int,
        modes: dict[tuple[str, str, str], bool],
        *, big_still_enabled: Callable[[], bool] | None = None,
    ) -> None:
        now = now_ny()
        observed_at = datetime.now(UTC)
        proposals: dict[str, tuple[str, ...]] = {}
        try:
            self.demand = await asyncio.to_thread(self.history.demand, now, scanner.upcoming)
        except (OSError, SQLiteError):
            self.demand = {}
            log.exception("Недоступна статистика спроса")
        big_enabled = modes.get(("big", "", ""), False)
        if big_enabled or self.live_big or self.big_queue is not None:
            if self.big_queue is None:
                self.big_queue = BigQueue(self.history.path.with_name("reborn_big.sqlite3"))
            candidates = await asyncio.to_thread(self.big_queue.reconcile, scanner.upcoming, enabled=big_enabled)
            if big_enabled:
                proposals["big"] = candidates
            if self.live_big and big_still_enabled is not None:
                await self.big_queue.take_one(scanner, provider_id, candidates, enabled=big_still_enabled)
        dispatch = self.dispatch
        if dispatch and dispatch.day == now.date() and any(on and key[0] in {"autofix", "double"} for key, on in modes.items()):
            driver_proposals, inputs = await self.driver_proposals(scanner, dispatch, provider_id, modes, now)
            proposals.update(driver_proposals)
        else:
            self.no_work_since.clear()
            inputs = {}
        if inputs or modes.get(("big", "", "")):
            inputs.update(
                now=now.isoformat(),
                modes=[(*key, on) for key, on in sorted(modes.items())],
                proposals=proposals,
            )
            try:
                await asyncio.to_thread(self.history.record, observed_at, scanner.upcoming, inputs)
            except (OSError, SQLiteError):
                log.exception("Не удалось сохранить снимок предварительного расчёта Reborn")
        for key, trips in proposals.items():
            if trips and self.last_proposals.get(key) != trips:
                log.info("Reborn, предварительный расчёт %s: %s", key, ", ".join(trips))
        self.last_proposals = proposals

    async def driver_proposals(
        self, scanner: Scanner, dispatch: DispatchSnapshot, provider_id: int,
        modes: dict[tuple[str, str, str], bool], now: datetime,
    ) -> tuple[dict[str, tuple[str, ...]], dict]:
        shifts = dispatch.shifts
        assignments = dispatch.assignments
        own = {trip.trip_id: trip for trip in await scanner.own_trips(provider_id)}
        drivers = sorted(dispatch.drivers, key=lambda driver: driver.driver_id)
        market = [
            trip for trip in scanner.upcoming
            if trip.trip_id not in own and trip.pickup and trip.dropoff
            and trip.pickup_at[:10] == now.date().isoformat()
        ]
        reserved: set[int] = set()
        proposals = {}
        waiting = {}
        for driver in drivers:
            did = driver.driver_id
            fix = modes.get(("autofix", did, ""), modes.get(("autofix", "", ""), False))
            double_setting = modes.get(("double", did, ""))
            doubles = double_setting is not False
            shift = shifts.get(did)
            if not (fix or double_setting) or shift is None:
                continue
            start = datetime.combine(now.date(), time.fromisoformat(shift.start))
            end = datetime.combine(now.date(), time.fromisoformat(shift.end))
            # Соседние календарные дни сейчас не загружаются.
            if not start <= now < end:
                continue
            # Без сопоставления зон ASM нельзя гарантировать соблюдение запрета.
            if any(on and mode == "blacklist" and driver_id == did for (mode, driver_id, _), on in modes.items()):
                continue
            counties = {
                parse_county(zone) for (mode, driver_id, zone), on in modes.items()
                if on and mode == "lock" and driver_id == did
            }
            mine = [a for a in assignments if a.active and a.driver_id == did]
            if any(a.trip_id not in own or not own[a.trip_id].pickup or not own[a.trip_id].dropoff for a in mine):
                continue
            anchors = [own[a.trip_id] for a in mine if a.on_trip]
            if len(anchors) > 1:
                continue
            if anchors:
                anchor = trip_end(anchors[0])
                origin = Stop(anchor.point, max(now, anchor.at))
            elif driver.point:
                origin = Stop(driver.point, now)
            else:
                continue
            future = sorted(
                (replace(own[a.trip_id], pay=a.cost) for a in mine if not a.on_trip),
                key=lambda trip: trip.pickup_at,
            )
            if future and future[0].pickup_deadline < now:
                continue
            pool = [
                trip for trip in market if trip.id not in reserved
                and (not counties or trip.pickup_county in counties)
                and (not trip.wheelchair or (driver.wheelchair_spaces > 0 and trip.passengers == 1))
            ]
            blocks = candidate_blocks(pool, doubles, relaxed=False, capacity=driver.passenger_limit)
            old, choice = repair_connection(blocks, origin, future, end) if fix else (None, None)
            if old is not None and choice is None:
                since = self.no_work_since.get(did, now)
                waiting[did] = since
                if now - since >= RELAX_AFTER:
                    relaxed = candidate_blocks(pool, doubles, relaxed=True, capacity=driver.passenger_limit)
                    old, choice = repair_connection(relaxed, origin, future, end, RELAXED_DEADHEAD)
            if old is not None and choice is None:
                proposals[f"driver {did}"] = ("разрыв без замены", old.trip_id)
                continue
            if choice is None:
                choice = choose_gap(blocks, origin, future, end, MAX_DEADHEAD, paired_only=not fix,
                                    demand=self.demand)
            if choice is None and origin.at <= now + GAP_HORIZON:
                since = self.no_work_since.get(did, now)
                waiting[did] = since
                if now - since >= RELAX_AFTER:
                    relaxed = candidate_blocks(pool, doubles, relaxed=True, capacity=driver.passenger_limit)
                    choice = choose_gap(relaxed, origin, future, end,
                                        RELAXED_DEADHEAD, paired_only=not fix, demand=self.demand)
            if choice is None and fix:
                old, choice = choose_swap(blocks, origin, future, end)
            if choice is not None:
                reserved.update(t.id for t in choice.trips)
                proposals[f"driver {did}"] = (
                    *((f"замена {old.trip_id}",) if old else ("свободное окно",)),
                    *(t.trip_id for t in choice.trips),
                )
        inputs = {
            "drivers": [
                {
                    "id": driver.driver_id,
                    "passenger_limit": driver.passenger_limit,
                    "wheelchair_spaces": driver.wheelchair_spaces,
                    "point": asdict(driver.point) if driver.point else None,
                    "updated_at": driver.updated_at.isoformat() if driver.updated_at else None,
                }
                for driver in drivers
            ],
            "assignments": [asdict(assignment) for assignment in assignments],
            "shifts": {driver_id: asdict(shift) for driver_id, shift in shifts.items()},
            "own_trips": [trip_snapshot(trip) for trip in own.values()],
            "no_work_since": {driver_id: since.isoformat() for driver_id, since in self.no_work_since.items()},
        }
        self.no_work_since = waiting
        return proposals, inputs


def choose_gap(
    blocks: list[Block], origin: Stop, future: list[Trip], end: datetime, max_deadhead: int, *,
    paired_only: bool, demand: dict[tuple[int, int, int], int] | None = None,
) -> Block | None:
    best = None
    best_rank = None
    for block in blocks:
        if paired_only and len(block.trips) != 2:
            continue
        if block.start_at > origin.at + GAP_HORIZON:
            continue
        deadhead = drive_minutes(origin.point, block.start, origin.at)
        if deadhead > max_deadhead:
            continue
        block = timed_block(block, origin, end)
        if block is None or not fits_tail(block, future, end):
            continue
        occupied = (block.end_at - origin.at).total_seconds() / 60
        count = (demand or {}).get((block.end_at.hour, *demand_cell(block.end)), 0) if not future else 0
        # Ограниченная поправка до 10% при отсутствии следующего назначения.
        bonus = 0.1 * count / (count + 10)
        rank = (block.pay / max(occupied, 1) * (1 + bonus), -deadhead)
        if best_rank is None or rank > best_rank:
            best, best_rank = block, rank
    return best


def pickup_stop(trip: Trip) -> Stop:
    assert trip.pickup is not None
    return Stop(trip.pickup, trip.pickup_deadline)


def repair_connection(
    blocks: list[Block], origin: Stop, future: list[Trip], end: datetime, max_deadhead: int = MAX_DEADHEAD,
) -> tuple[Trip | None, Block | None]:
    """Ищем замену первой недостижимой подаче без порога прироста цены."""
    for index, old in enumerate(future):
        scheduled = timed_block(Block.of((old,)), origin, end)
        if scheduled is not None:
            origin = Stop(scheduled.end, scheduled.end_at)
            continue
        # Попутные назначения могут быть уже согласованным даблом в ASM.
        if index and find_doubles(future[index - 1:index + 1], GroupRules(max_passengers=5)):
            return old, None
        replacement = choose_gap(blocks, origin, future[index + 1:], end, max_deadhead, paired_only=False)
        return old, replacement
    return None, None


def choose_swap(
    blocks: list[Block], origin: Stop, future: list[Trip], end: datetime,
) -> tuple[Trip | None, Block | None]:
    for i, old in enumerate(future):
        next_pickup = pickup_stop(future[i + 1]) if i + 1 < len(future) else None
        old_start = datetime.fromisoformat(old.pickup_at)
        old_value = slot_value(Block.of((old,)), origin, next_pickup, end)
        if old_value is None:
            old_value = old.pay
        min_gain = max(MIN_GAIN_DOLLARS, abs(old_value) * MIN_GAIN_SHARE)
        best, best_value = None, None
        for block in blocks:
            if abs(block.start_at - old_start) > timedelta(minutes=MAX_SHIFT_MINUTES):
                continue
            block = timed_block(block, origin, end)
            if block is None or not fits_tail(block, future[i + 1:], end):
                continue
            value = slot_value(block, origin, next_pickup, end)
            if value is not None and value - old_value >= min_gain and (best_value is None or value > best_value):
                best, best_value = block, value
        if best is not None:
            return old, best
        scheduled = timed_block(Block.of((old,)), origin, end)
        if scheduled is None:
            break
        origin = Stop(scheduled.end, scheduled.end_at)
    return None, None
