from datetime import datetime

from bot.asm import Assignment
from bot.fixer import Stop, suggest_swaps
from bot.models import Point, Trip
from bot.notifier import build_messages, new_cancellations
from bot.scanner import ScanResult
from bot.timefilter import TimeWindow

HOME = Point(40.65, -73.95)
NEAR_HOME = Point(40.655, -73.952)
NEAR_HOME_2 = Point(40.656, -73.951)
QUEENS = Point(40.72, -73.80)
NEAR_QUEENS = Point(40.722, -73.802)
FAR = Point(40.88, -73.85)
WIN = TimeWindow("08:00", "14:00")


def trip(i: int, pu: str, do: str, pick: Point, drop: Point, pay: float) -> Trip:
    return Trip(i, f"T{i}", f"2026-11-30 {pu}:00", "Kings", "Queens", "", "", pick, drop, 8, pay, 1, "",
                f"2026-11-30 {do}:00")


def test_suggests_double_instead_of_far_cheap_trip() -> None:
    origin = Stop(HOME, datetime(2026, 11, 30, 8, 0))
    bad = trip(1, "08:40", "09:10", FAR, QUEENS, 20)  # далеко ехать и дёшево
    kept = trip(2, "10:00", "10:30", NEAR_QUEENS, HOME, 30)
    a = trip(11, "08:30", "09:00", NEAR_HOME, QUEENS, 30)
    b = trip(12, "08:35", "09:05", NEAR_HOME_2, NEAR_QUEENS, 30)
    swaps = suggest_swaps([bad, kept], origin, [a, b], WIN, set())
    assert len(swaps) == 1
    assert swaps[0].old.id == 1 and sorted(t.id for t in swaps[0].new.trips) == [11, 12]
    assert swaps[0].gain > 5


def test_no_swap_when_market_breaks_next_trip_or_outside_window() -> None:
    origin = Stop(HOME, datetime(2026, 11, 30, 8, 0))
    mine = trip(1, "08:30", "09:00", NEAR_HOME, QUEENS, 25)
    nxt = trip(2, "09:20", "09:50", NEAR_QUEENS, HOME, 30)
    too_long = trip(11, "08:30", "09:30", NEAR_HOME, FAR, 60)  # из Бронкса к 9:20 в Квинс не успеть
    assert suggest_swaps([mine, nxt], origin, [too_long], WIN, set()) == []
    out = trip(3, "15:00", "15:30", NEAR_HOME, QUEENS, 10)
    assert suggest_swaps([out], origin, [trip(12, "15:00", "15:30", NEAR_HOME, QUEENS, 80)], WIN, set()) == []


def test_new_cancellations_quiet_first_time() -> None:
    now = [Assignment("A", "7", "CN", False, canceled=True), Assignment("B", "7", "DR", True)]
    assert new_cancellations(None, now) == []
    assert [a.trip_id for a in new_cancellations({"A": False, "B": False}, now)] == ["A"]
    assert new_cancellations({"A": True, "B": False}, now) == []


def test_good_trips_not_sent_unless_alerts_on() -> None:
    good = Trip(1, "T1", "2026-11-30 09:00:00", "Kings", "Kings", "", "", HOME, NEAR_HOME, 2, 20, 1, "",
                "2026-11-30 09:10:00")
    result = ScanResult(total=1, upcoming=[good], fresh=[good], new_groups=[], first_run=False)
    assert build_messages(result, None, with_good=False) == []
    assert "хорошие" in build_messages(result, None, with_good=True)[0][0]


def test_no_swap_with_trip_at_other_time() -> None:
    # Убрать вечерний трип и взять утренний нельзя: замена — только на то же время.
    origin = Stop(HOME, datetime(2026, 11, 30, 8, 0))
    evening = trip(1, "21:50", "22:20", NEAR_HOME, QUEENS, 10)
    morning = Trip(11, "T11", "2026-12-01 09:50:00", "Kings", "Queens", "", "", NEAR_HOME, QUEENS, 8, 59, 1, "",
                   "2026-12-01 10:40:00")
    same_day = trip(12, "13:00", "13:30", NEAR_HOME, QUEENS, 59)
    day = TimeWindow("00:00", "23:59")
    assert suggest_swaps([evening], origin, [morning, same_day], day, set()) == []
    near = trip(13, "22:00", "22:30", NEAR_HOME, QUEENS, 59)
    assert [s.new.trips[0].id for s in suggest_swaps([evening], origin, [morning, near], day, set())] == [13]


def test_new_triple_notified_double_not() -> None:
    from bot.scoring import find_groups
    a = trip(1, "09:00", "09:30", NEAR_HOME, QUEENS, 40)
    b = trip(2, "09:05", "09:35", NEAR_HOME_2, NEAR_QUEENS, 40)
    c = trip(3, "09:10", "09:40", HOME, QUEENS, 40)
    triple = find_groups([a, b, c], 3)
    assert len(triple) == 1
    result = ScanResult(total=3, upcoming=[a, b, c], fresh=[], new_groups=triple, first_run=False)
    assert "ТРИПЛ" in build_messages(result, None, with_good=False)[0][0]
