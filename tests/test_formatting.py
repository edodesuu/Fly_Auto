from bot.formatting import trip_line
from bot.models import Point, Trip


def make(level: str, passengers: int) -> Trip:
    return Trip(1, "T1", "2026-11-30 09:00:00", "Kings", "Queens", "", "", Point(40.65, -73.95),
                Point(40.72, -73.80), 8, 30, passengers, level, "2026-11-30 09:30:00")


def test_trip_line_shows_passengers_and_wheelchair() -> None:
    wav = trip_line(make("WAV-DD", 2))
    assert "👥2" in wav and "♿" in wav and "WAV-DD" in wav
    liv = trip_line(make("LIV", 1))
    assert "👥1" in liv and "♿" not in liv
    assert make("ABWC-CC", 1).wheelchair
