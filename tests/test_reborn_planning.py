import asyncio
import json
import logging
import sqlite3
import zlib
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bot.models import Point, Trip
from bot.asm import Assignment
from bot.planner import Block, Stop
from bot.reborn_history import PreviewHistory
from bot.reborn_big import BigQueue
from bot.reborn_planning import candidate_blocks, choose_gap, choose_shift_gap, repair_connection, slot_value, timed_block


NOW = datetime(2026, 11, 30, 10)
HERE = Point(40.66, -73.95)


def test_big_queue_keeps_submitted_trip_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "big.sqlite3"
    market = [trip(1, 20, 44), trip(2, 25, 43.99)]
    queue = BigQueue(path)
    assert queue.reconcile(market, enabled=True) == ("T1",)
    assert queue.mark_submitted("T1")
    queue = BigQueue(path)
    assert queue.reconcile([], enabled=False) == ()
    assert queue.reconcile(market, enabled=True) == ()
    assert not queue.mark_submitted("T1")
    queue.confirm({"T1"})
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT trip_id, status FROM big_queue").fetchall() == [("T1", "confirmed")]


def test_big_queue_waits_for_asm_confirmed(tmp_path: Path, caplog) -> None:
    class MissingThenConfirmed:
        rows: list[Assignment] = []

        async def assignments(self, day, *, include_unassigned):
            assert day == NOW.date()
            assert include_unassigned
            return self.rows

    queue = BigQueue(tmp_path / "big.sqlite3")
    queue.reconcile([trip(1, 20, 44)], enabled=True)
    assert queue.mark_submitted("T1")
    asm = MissingThenConfirmed()
    asyncio.run(queue.reconcile_asm(asm))
    assert queue.has_pending_attempt()
    asm.rows = [Assignment("T1", "", "C", True)]
    with caplog.at_level(logging.INFO, logger="bot.reborn_big"):
        asyncio.run(queue.reconcile_asm(asm))
        asyncio.run(queue.reconcile_asm(asm))
    assert caplog.messages.count("/big: T1 зачислен в Confirmed в ASM") == 1
    assert not queue.has_pending_attempt()
    assert queue.reconcile([trip(1, 20, 44)], enabled=True) == ()


def test_lpu_allows_same_scheduled_time_and_propagates_delay() -> None:
    first = trip(1, 10)
    second = replace(trip(2, 10), latest_pickup_at="2026-11-30 10:30:00")
    origin = Stop(HERE, NOW + timedelta(minutes=15))
    end = NOW + timedelta(hours=3)
    assert timed_block(Block.of((first, second)), origin, end) is None
    first = replace(first, latest_pickup_at="2026-11-30 10:15:00")
    planned = Block.of((first, second))
    actual = timed_block(planned, origin, end)
    assert actual and actual.end_at > planned.end_at
    assert actual.trips == planned.trips


def test_gap_rejected_when_delay_breaks_later_pickup() -> None:
    origin = Stop(HERE, NOW)
    end = NOW + timedelta(hours=3)
    blocks = [Block.of((trip(1, 10),))]
    next_trip = replace(trip(2, 11), latest_pickup_at="2026-11-30 11:00:00")
    assert choose_gap(blocks, origin, [next_trip], end, 20, paired_only=False)
    assert choose_gap(blocks, origin, [next_trip, trip(3, 12)], end, 20, paired_only=False) is None


def test_gap_search_can_place_candidate_after_an_existing_assignment() -> None:
    origin = Stop(HERE, NOW)
    end = NOW + timedelta(hours=3)
    scheduled = trip(1, 5)
    block = Block.of((trip(2, 45),))
    assert choose_gap([block], origin, [scheduled], end, 20, paired_only=False) is None
    assert choose_shift_gap([block], origin, [scheduled], end, 20, paired_only=False, demand={}) == block


def test_demand_counts_each_trip_once_on_previous_matching_weekdays(tmp_path: Path) -> None:
    history = PreviewHistory(tmp_path / "history.sqlite3")
    for _ in range(2):
        assert history.demand(NOW, [trip(1, 20)]) == {}
    assert history.demand(NOW + timedelta(days=1), []) == {}
    assert list(history.demand(NOW + timedelta(days=7), []).values()) == [1]


def trip(index: int, minute: int, pay: float = 20) -> Trip:
    pickup = NOW + timedelta(minutes=minute)
    return Trip(index, f"T{index}", pickup.isoformat(" "), "Kings", "Kings", "", "",
                HERE, HERE, 2, pay, 1, "")


def test_relaxed_search_preserves_shift_and_next_pickup() -> None:
    origin = Stop(HERE, NOW)
    candidate = trip(1, 20, pay=1)
    assert candidate_blocks([candidate], doubles=False, relaxed=False) == []
    blocks = candidate_blocks([candidate], doubles=False, relaxed=True)
    assert choose_gap(blocks, origin, [], NOW + timedelta(hours=1), 35, paired_only=False) == blocks[0]
    cutoff = blocks[0].end_at - timedelta(minutes=1)
    assert choose_gap(blocks, origin, [], cutoff, 35, paired_only=False) is None
    assert slot_value(blocks[0], origin, Stop(HERE, cutoff), NOW + timedelta(hours=1)) is None


def test_double_requires_both_pickups_to_be_reachable() -> None:
    block = Block.of((trip(1, 20), trip(2, 20)))
    assert slot_value(block, Stop(HERE, NOW), None, NOW + timedelta(hours=2)) is None


def test_repair_replaces_unreachable_second_trip_even_when_cheaper() -> None:
    first = trip(1, 10)
    broken = replace(trip(2, 11, 90), pickup=Point(40.9, -73.8))
    replacement = Block.of((trip(3, 45, 40),))
    origin = Stop(HERE, NOW)
    end = NOW + timedelta(hours=3)
    assert repair_connection([replacement], origin, [first, broken], end) == (broken, replacement)
    assert repair_connection([replacement], origin, [first, broken, trip(4, 44)], end) == (broken, None)


def test_double_respects_vehicle_limit_and_wheelchair_configuration() -> None:
    pair = [replace(trip(i, i * 10), passengers=2) for i in (1, 2)]
    assert len(candidate_blocks(pair, True, True, capacity=3)) == 2
    assert len(candidate_blocks(pair, True, True, capacity=4)) == 3
    pair[1] = replace(pair[1], service_level="WAV")
    assert len(candidate_blocks(pair, True, True, capacity=4)) == 2


def test_history_reuses_market_data_and_keeps_each_observation(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    history = PreviewHistory(path)
    candidate = replace(trip(1, 20), pickup_address="not part of the replay")
    now = NOW.replace(tzinfo=UTC)
    history.record(now, [candidate], {"proposals": {}})
    history.record(now + timedelta(seconds=30), [candidate], {"proposals": {"big": ["T1"]}})
    with closing(sqlite3.connect(path)) as db:
        markets = db.execute("SELECT payload FROM markets").fetchall()
        observations = db.execute("SELECT payload FROM observations ORDER BY id").fetchall()
    assert len(markets) == 1
    assert len(observations) == 2
    assert "pickup_address" not in json.loads(zlib.decompress(markets[0][0]))[0]
    assert json.loads(zlib.decompress(observations[1][0])) == {"proposals": {"big": ["T1"]}}
