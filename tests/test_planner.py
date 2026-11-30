from datetime import datetime

from bot.asm import DriverLocation, find_driver
from bot.models import Point, Trip
from bot.planner import Plan, drive_minutes, is_better, plan_route
from bot.timefilter import TimeWindow

HOME = Point(40.65, -73.95)  # Бруклин
NEAR_HOME = Point(40.655, -73.952)
NEAR_HOME_2 = Point(40.656, -73.951)
QUEENS = Point(40.72, -73.80)
NEAR_QUEENS = Point(40.722, -73.802)
FAR = Point(40.88, -73.85)  # Бронкс
WIN = TimeWindow("08:00", "12:00")


def trip(i: int, pu: str, do: str, pick: Point, drop: Point, pay: float) -> Trip:
    return Trip(i, f"T{i}", f"2026-11-30 {pu}:00", "Kings", "Queens", "", "", pick, drop, 8, pay, 1, "",
                f"2026-11-30 {do}:00")


def test_drive_minutes_reasonable() -> None:
    assert 20 < drive_minutes(HOME, QUEENS) < 50


def test_plan_prefers_double_near_driver_and_chains() -> None:
    a = trip(1, "08:30", "09:00", NEAR_HOME, QUEENS, 30)
    b = trip(2, "08:35", "09:05", NEAR_HOME_2, NEAR_QUEENS, 30)
    far = trip(3, "08:30", "09:00", FAR, QUEENS, 35)
    nxt = trip(4, "09:45", "10:20", NEAR_QUEENS, HOME, 28)  # дабл до Квинса реально кончается ~9:30
    plan = plan_route(HOME, datetime(2026, 11, 30, 8, 0), [far, a, b, nxt], WIN)
    assert [sorted(t.id for t in leg.block.trips) for leg in plan.legs] == [[1, 2], [4]]


def test_plan_skips_unreachable_and_outside_window() -> None:
    late = trip(1, "08:05", "08:30", FAR, QUEENS, 50)  # из Бруклина в Бронкс за 5 минут не успеть
    outside = trip(2, "13:00", "13:30", NEAR_HOME, QUEENS, 50)
    assert plan_route(HOME, datetime(2026, 11, 30, 8, 0), [late, outside], WIN).legs == []


def test_exclude_and_is_better() -> None:
    a = trip(1, "08:30", "09:00", NEAR_HOME, QUEENS, 30)
    assert plan_route(HOME, datetime(2026, 11, 30, 8, 0), [a], WIN, exclude={1}).legs == []
    one = plan_route(HOME, datetime(2026, 11, 30, 8, 0), [a], WIN)
    assert is_better(one, Plan()) and not is_better(one, one)


def test_find_driver_by_first_or_last_name() -> None:
    ds = [DriverLocation("1", "ADIL, UZAIR", "LF-0050", None, None),
          DriverLocation("2", "AKHMEDOV, AKHMADJAN", "LF-0063", None, None)]
    assert [d.driver_id for d in find_driver(ds, "uzair")] == ["1"]
    assert [d.driver_id for d in find_driver(ds, "akh")] == ["2"]


def test_join_drivers_by_car_and_skip_inactive() -> None:
    from bot.asm import join_drivers
    drivers = [
        {"DRIVER_ID": 7, "CAR_ID": 1, "LAST_NAME": "ADIL", "FIRST_NAME": "UZAIR", "STATUS": "A"},
        {"DRIVER_ID": 8, "CAR_ID": 2, "LAST_NAME": "OLD", "FIRST_NAME": "ONE", "STATUS": "NA"},
        {"DRIVER_ID": 9, "CAR_ID": 3, "LAST_NAME": "NO", "FIRST_NAME": "GPS", "STATUS": "A"},
    ]
    cars = [
        {"CAR_ID": 1, "INV_NR": "LF-0050", "LAST_KNOWN_LAT": "40.65", "LAST_KNOWN_LON": "-73.95",
         "LAST_KNOWN_LAT_LON_UPD_DT": datetime(2026, 11, 30, 10, 0)},
        {"CAR_ID": 3, "INV_NR": "LF-0063", "LAST_KNOWN_LAT": None, "LAST_KNOWN_LON": None},
    ]
    got = join_drivers(drivers, cars)
    assert [(d.driver_id, d.name, d.vehicle) for d in got] == [("7", "ADIL, UZAIR", "LF-0050"), ("9", "NO, GPS", "LF-0063")]
    assert got[0].point == Point(40.65, -73.95) and got[1].point is None


def test_route_start_from_last_assigned_dropoff() -> None:
    from bot.asm import Assignment
    from bot.dispatch import route_start
    driver = DriverLocation("7", "ADIL, UZAIR", "LF-0050", HOME, None)
    early = trip(1, "08:00", "08:40", HOME, NEAR_HOME, 0)
    last = trip(2, "09:30", "10:15", NEAR_HOME, QUEENS, 0)
    canceled = trip(3, "11:00", "11:30", QUEENS, FAR, 0)
    other = trip(4, "12:00", "12:30", QUEENS, FAR, 0)
    assignments = [Assignment("T1", "7", "DR", True), Assignment("T2", "7", "DR", True),
                   Assignment("T3", "7", "CN", False), Assignment("T4", "8", "DR", True)]
    now = datetime(2026, 11, 30, 7, 0)
    start, at, after = route_start(driver, assignments, [early, last, canceled, other], WIN, now)
    assert after is last and start == QUEENS and at == datetime(2026, 11, 30, 10, 15)
    start, at, after = route_start(driver, [], [early], WIN, now)
    assert after is None and start == HOME and at == datetime(2026, 11, 30, 8, 0)
