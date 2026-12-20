"""Снимки входных данных предварительного расчёта для последующего воспроизведения."""

import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path

from bot.models import Point, Trip


def demand_cell(point: Point) -> tuple[int, int]:
    # Примерно 2 × 2 км в Нью-Йорке, до подключения границ зон ASM.
    return round(point.lat * 55), round(point.lng * 42)


def trip_snapshot(trip: Trip) -> dict:
    return {
        "id": trip.id,
        "trip_id": trip.trip_id,
        "pickup_at": trip.pickup_at,
        "latest_pickup_at": trip.latest_pickup_at,
        "dropoff_at": trip.dropoff_at,
        "pickup_county": trip.pickup_county,
        "dropoff_county": trip.dropoff_county,
        "pickup": (trip.pickup.lat, trip.pickup.lng) if trip.pickup else None,
        "dropoff": (trip.dropoff.lat, trip.dropoff.lng) if trip.dropoff else None,
        "mileage": trip.mileage,
        "pay": trip.pay,
        "passengers": trip.passengers,
        "service_level": trip.service_level,
    }


class PreviewHistory:
    def __init__(self, path: Path) -> None:
        self.path = path

    def demand(self, now: datetime, market: list[Trip]) -> dict[tuple[int, int, int], int]:
        """Уникальные доступные подачи по часу и ячейке в тот же день недели."""
        day = now.date().isoformat()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS demand (
                day TEXT, weekday INTEGER, hour INTEGER, x INTEGER, y INTEGER, trip_id TEXT,
                PRIMARY KEY (day, trip_id))""")
            db.executemany(
                "INSERT OR IGNORE INTO demand VALUES (?, ?, ?, ?, ?, ?)",
                ((day, now.weekday(), int(t.pickup_at[11:13]), *demand_cell(t.pickup), t.trip_id)
                 for t in market if t.pickup and t.pickup_at[:10] == day),
            )
            return {
                (hour, x, y): count for hour, x, y, count in db.execute(
                    """SELECT hour, x, y, count(*) FROM demand
                       WHERE weekday = ? AND day < ? GROUP BY hour, x, y""", (now.weekday(), day)
                )
            }

    def record(self, observed_at: datetime, market: list[Trip], inputs: dict) -> None:
        market_json = json.dumps(
            [trip_snapshot(trip) for trip in sorted(market, key=lambda trip: trip.id)],
            separators=(",", ":"), sort_keys=True,
        ).encode()
        digest = hashlib.sha256(market_json).digest()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                "CREATE TABLE IF NOT EXISTS markets (digest BLOB PRIMARY KEY, payload BLOB NOT NULL)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY, observed_at TEXT NOT NULL,
                    market_digest BLOB NOT NULL REFERENCES markets(digest),
                    payload BLOB NOT NULL
                )"""
            )
            db.execute("INSERT OR IGNORE INTO markets VALUES (?, ?)", (digest, zlib.compress(market_json)))
            packed = zlib.compress(json.dumps(inputs, separators=(",", ":")).encode())
            db.execute(
                "INSERT INTO observations (observed_at, market_digest, payload) VALUES (?, ?, ?)",
                (observed_at.isoformat(timespec="microseconds"), digest, packed),
            )
