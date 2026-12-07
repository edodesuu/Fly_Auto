"""/steal: разбор ответов triplink (protobuf) и слежение за забранными трипами."""

import struct
from datetime import datetime

from bot import protobuf as pb
from bot.steal import StealWatch, available_in, steal_window, taken, trip_card
from bot.triplink import STATUS_AVAILABLE, TriplinkTrip, parse_details, parse_list_trip, trip_get_request


def _stop(address: str, at: str) -> bytes:
    return pb.encode([(1, "stop"), (3, pb.encode([(2, address)])), (4, at)])


def _list_trip(trip_id: str, pu: str, status: int = STATUS_AVAILABLE) -> bytes:
    return pb.encode([
        (1, trip_id), (12, status),
        (13, _stop("3820 BOWNE ST, FLUSHING, NY, 11354", pu)),
        (14, _stop("436 E 14 ST, NEW YORK, NY, 10009", pu[:11] + "07:59:57")),
        (25, pb.encode([(1, "BARBARA"), (3, "MYERS")])),
        (27, "41.76"),
    ])


def _trip(trip_id: str, pu: str, status: int = STATUS_AVAILABLE) -> TriplinkTrip:
    return parse_list_trip(_list_trip(trip_id, pu, status))


def test_parse_list_trip() -> None:
    t = _trip("2663063445", "2026-12-07 07:24:00")
    assert (t.trip_id, t.pu_time, t.do_time) == ("2663063445", "2026-12-07 07:24:00", "2026-12-07 07:59:57")
    assert t.pu_address.startswith("3820 BOWNE ST") and t.do_address.startswith("436 E 14 ST")
    assert (t.pax_name, t.status, t.rate) == ("BARBARA MYERS", STATUS_AVAILABLE, "41.76")


def test_parse_details_prefers_default_phone() -> None:
    trip = pb.encode([(1, "x")]) + bytes([7 << 3 | pb.FIXED64]) + struct.pack("<d", 9.5)
    phones = [pb.encode([(2, "+10000000000")]), pb.encode([(2, "+16468360815"), (5, 1)])]
    reply = pb.encode([(1, trip)] + [(5, p) for p in phones])
    assert parse_details(reply) == (9.5, "+16468360815")


def test_grpc_web_round_trip() -> None:
    body = pb.grpc_web_frame(pb.encode([(1, _list_trip("1", "2026-12-07 07:00:00"))]))
    body += b"\x80" + struct.pack(">I", 15) + b"grpc-status:0\r\n"
    payload, trailers = pb.parse_grpc_web(body)
    assert trailers["grpc-status"] == "0"
    assert parse_list_trip(pb.decode(payload)[1][0]).trip_id == "1"


def test_trip_get_request_matches_portal() -> None:
    # Тело из HAR портала без пустого search: page 1, per_page 100, даты, сортировка по pickup.
    assert pb.decode(trip_get_request("2026-12-07", 1)) == {
        1: [1], 2: [100], 9: [b"2026-12-07"], 10: [b"2026-12-07"], 22: [2], 23: [1]}


def test_steal_window_is_one_hour_from_now_or_given_time() -> None:
    now = datetime(2026, 12, 7, 6, 3, 10)
    assert steal_window(now, None) == ("2026-12-07 06:03:10", "2026-12-07 07:03:10")
    assert steal_window(now, "14:30") == ("2026-12-07 14:30:00", "2026-12-07 15:30:00")
    assert steal_window(datetime(2026, 12, 7, 23, 30), None)[1] == "2026-12-07 23:59:59"


def test_available_in_filters_window_and_status() -> None:
    trips = [_trip("b", "2026-12-07 06:40:00"), _trip("a", "2026-12-07 06:10:00"),
             _trip("late", "2026-12-07 07:10:00"), _trip("busy", "2026-12-07 06:20:00", status=5)]
    found = available_in(trips, "2026-12-07 06:00:00", "2026-12-07 07:00:00")
    assert [t.trip_id for t in found] == ["a", "b"]


def test_taken_reports_disappeared_and_assigned_once() -> None:
    a, b, c = (_trip(x, "2026-12-07 06:30:00") for x in "abc")
    watch = StealWatch(1, "2026-12-07 06:00:00", "2026-12-07 07:00:00", {t.trip_id: t for t in (a, b, c)})
    current = [a, _trip("b", "2026-12-07 06:30:00", status=5)]
    assert sorted(t.trip_id for t in taken(watch, current)) == ["b", "c"]
    assert taken(watch, current) == []
    assert list(watch.trips) == ["a"]


def test_trip_card_has_all_fields() -> None:
    t = _trip("2663063445", "2026-12-07 07:24:00")
    t.miles, t.phone = 9.51, "+16468360815"
    card = trip_card(t)
    for part in ("2663063445", "9.5 mi", "PU 07:24", "DO 07:59", "BOWNE", "E 14 ST", "BARBARA MYERS",
                 "+16468360815"):
        assert part in card
