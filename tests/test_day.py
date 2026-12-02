from datetime import datetime

from bot.asm import Assignment, parse_shifts
from bot.day import day_income, reimagine, shift_hours
from bot.models import Point, Trip
from bot.planner import Stop
from bot.timefilter import TimeWindow

HOME = Point(40.65, -73.95)
NEAR_HOME = Point(40.655, -73.952)
QUEENS = Point(40.72, -73.80)
FAR = Point(40.88, -73.85)


def trip(i: int, pu: str, do: str, pick: Point, drop: Point, pay: float) -> Trip:
    return Trip(i, f"T{i}", f"2026-11-30 {pu}:00", "Kings", "Queens", "", "", pick, drop, 8, pay, 1, "",
                f"2026-11-30 {do}:00")


def test_day_income_counts_until_shift_end() -> None:
    mine = [
        Assignment("T1", "7", "DO", False, cost=30),
        Assignment("T2", "7", "PU", True, cost=25),
        Assignment("T3", "7", "DR", True, cost=40),
        Assignment("T4", "7", "DR", True, cost=50),  # pickup после смены
        Assignment("T5", "7", "CN", False, canceled=True, cost=99),
    ]
    trips = {"T3": trip(3, "12:00", "12:30", HOME, QUEENS, 0), "T4": trip(4, "18:00", "18:30", HOME, QUEENS, 0)}
    income = day_income(mine, trips, TimeWindow("08:00", "16:00"))
    assert income.total == 95
    assert [a.trip_id for a in income.after_shift] == ["T4"]
    assert shift_hours(TimeWindow("08:00", "16:00")) == 8
    assert shift_hours(TimeWindow("22:00", "06:00")) == 8


def test_parse_shifts_skips_empty_days() -> None:
    rows = [
        {"DRIVER_ID": 1, "START_TIME_1": "07:00", "END_TIME_1": "23:00", "START_TIME_2": "00:00", "END_TIME_2": "00:00"},
        {"DRIVER_ID": 2, "START_TIME_1": None, "END_TIME_1": None, "START_TIME_2": None, "END_TIME_2": None},
        {"DRIVER_ID": 3, "START_TIME_1": "06:00", "END_TIME_1": "10:00", "START_TIME_2": "14:00", "END_TIME_2": "18:00"},
    ]
    assert parse_shifts(rows) == {"1": TimeWindow("07:00", "23:00"), "3": TimeWindow("06:00", "18:00")}


def test_reimagine_drops_bad_booked_trip_for_better_market() -> None:
    origin = Stop(HOME, datetime(2026, 11, 30, 8, 0))
    booked_bad = trip(1, "08:40", "09:10", FAR, QUEENS, 15)  # далеко и дёшево
    market = trip(11, "08:30", "09:00", NEAR_HOME, QUEENS, 35)
    plan = reimagine(origin, [booked_bad], [market], TimeWindow("08:00", "12:00"), {1})
    assert 11 in plan.trip_ids and 1 not in plan.trip_ids


def test_reimagine_totals_compare_current_day_and_new_plan() -> None:
    from bot.day import DayIncome, ReimagineReport
    from bot.planner import Block, Leg, Plan
    income = DayIncome([Assignment("D", "7", "DO", False, cost=100)], [Assignment("P", "7", "PU", True, cost=20)],
                       [Assignment("A", "7", "DR", True, cost=40)], [])
    market = trip(11, "08:30", "09:00", NEAR_HOME, QUEENS, 70)
    plan = Plan([Leg(Block.of((market,)), 5, 0)])
    report = ReimagineReport(None, Stop(HOME, datetime(2026, 11, 30, 8, 0)), [], plan, income)
    assert report.current_total == 160
    assert report.new_total == 190
