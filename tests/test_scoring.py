from bot.formatting import chunk_lines, group_text
from bot.models import Point, Trip, parse_trip
from bot.scoring import find_doubles, find_groups, haversine_miles

BROOKLYN = Point(40.69521, -73.91033)
NEAR_BROOKLYN = Point(40.699, -73.915)
NEAR_BROOKLYN_2 = Point(40.697, -73.912)
BRONX = Point(40.86368, -73.82185)
NEAR_BRONX = Point(40.87, -73.83)
NEAR_BRONX_2 = Point(40.866, -73.826)
STATEN = Point(40.58, -74.15)


def trip(id_: int, at: str, pick: Point, drop: Point, pay: float, miles: float = 10, pax: int = 1) -> Trip:
    return Trip(id_, f"T-{id_}", at, "Kings", "Bronx", "", "", pick, drop, miles, pay, pax, "LIV")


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
    assert [[t.id for t in d.trips] for d in doubles] == [[1, 2]]
    assert doubles[0].total_pay == 65


def test_groups_use_each_trip_once_and_prefer_bigger() -> None:
    a = trip(1, "2026-11-30 08:00:00", BROOKLYN, BRONX, 30)
    b = trip(2, "2026-11-30 08:05:00", NEAR_BROOKLYN, NEAR_BRONX, 40)
    c = trip(3, "2026-11-30 08:10:00", NEAR_BROOKLYN_2, NEAR_BRONX_2, 20)
    assert len(find_doubles([a, b, c])) == 1
    triples = find_groups([a, b, c], 3, 3)
    assert [sorted(t.id for t in g.trips) for g in triples] == [[1, 2, 3]]
    assert "ТРИПЛ" in group_text(triples[0])


def test_multi_finds_four_and_respects_seats() -> None:
    base = [trip(i, f"2026-11-30 08:0{i}:00", NEAR_BROOKLYN, NEAR_BRONX, 25) for i in range(1, 5)]
    multi = find_groups(base, 3)
    assert len(multi) == 1 and len(multi[0].trips) == 4
    crowded = [trip(i, f"2026-11-30 08:0{i}:00", NEAR_BROOKLYN, NEAR_BRONX, 25, pax=2) for i in range(1, 4)]
    assert find_groups(crowded, 3) == []  # 6 пассажиров в одну машину не влезут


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
