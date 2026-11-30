from bot.formatting import chunk_lines
from bot.models import Point, Trip, parse_trip
from bot.scoring import find_doubles, haversine_miles

BROOKLYN = Point(40.69521, -73.91033)
NEAR_BROOKLYN = Point(40.699, -73.915)
BRONX = Point(40.86368, -73.82185)
NEAR_BRONX = Point(40.87, -73.83)
STATEN = Point(40.58, -74.15)


def trip(id_: int, at: str, pick: Point, drop: Point, pay: float, miles: float = 10) -> Trip:
    return Trip(id_, f"T-{id_}", at, "Kings", "Bronx", "", "", pick, drop, miles, pay, 1, "LIV")


def test_haversine_brooklyn_bronx_about_12_miles() -> None:
    assert 11 < haversine_miles(BROOKLYN, BRONX) < 13


def test_pay_per_mile_handles_zero_mileage() -> None:
    assert trip(1, "2026-11-30 08:00:00", BROOKLYN, BRONX, 40, 10).pay_per_mile == 4
    assert trip(2, "2026-11-30 08:00:00", BROOKLYN, BRONX, 40, 0).pay_per_mile == 0


def test_find_doubles_pairs_close_trips_only() -> None:
    a = trip(1, "2026-11-30 08:00:00", BROOKLYN, BRONX, 30)
    b = trip(2, "2026-11-30 08:15:00", NEAR_BROOKLYN, NEAR_BRONX, 35)
    other_way = trip(3, "2026-11-30 08:10:00", NEAR_BROOKLYN, STATEN, 50)
    too_late = trip(4, "2026-11-30 10:00:00", NEAR_BROOKLYN, NEAR_BRONX, 50)
    doubles = find_doubles([too_late, other_way, b, a])
    assert [(d.first.id, d.second.id) for d in doubles] == [(1, 2)]
    assert doubles[0].total_pay == 65


def test_find_doubles_uses_each_trip_once() -> None:
    a = trip(1, "2026-11-30 08:00:00", BROOKLYN, BRONX, 30)
    b = trip(2, "2026-11-30 08:05:00", NEAR_BROOKLYN, NEAR_BRONX, 40)
    c = trip(3, "2026-11-30 08:10:00", BROOKLYN, NEAR_BRONX, 20)
    doubles = find_doubles([a, b, c])
    assert len(doubles) == 1
    assert {doubles[0].first.id, doubles[0].second.id} == {1, 2}


def test_parse_trip_reads_marketplace_json() -> None:
    raw = {
        "id": 15759998,
        "trip_id": "STY-1-A",
        "scheduled_pick_up_timestamp": "2026-11-30 18:05:00",
        "leg": {
            "mileage": 10.2,
            "passenger_count": 2,
            "service_level": {"code": "LIV"},
            "pick_up": {"location": {"street_address": "225 W 129TH ST", "city": "NEW YORK",
                                     "county": {"name": "New York"},
                                     "coordinates": {"lat": 40.81, "lng": -73.94}}},
            "drop_off": {"location": {"street_address": None, "city": "BRONX",
                                      "county": {"name": "Bronx"}, "coordinates": None}},
        },
        "prices": {"delivery_cost": 37.44},
    }
    t = parse_trip(raw)
    assert t.pay == 37.44 and t.passengers == 2
    assert t.pickup == Point(40.81, -73.94) and t.dropoff is None
    assert t.pickup_address == "225 W 129TH ST, NEW YORK" and t.dropoff_address == "BRONX"


def test_chunk_lines_respects_limit() -> None:
    chunks = chunk_lines("H", ["x" * 1000] * 10)
    assert len(chunks) > 1 and all(len(c) <= 4000 for c in chunks)
