"""Проверяет подбор Reborn на сохранённых снимках, выводит только счётчики."""

import argparse
import asyncio
import json
import sqlite3
import sys
import zlib
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.asm import Assignment, DriverLocation
from bot.asm_grid import GridTiming
from bot.models import Point, Trip
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchSnapshot, RebornPreview
from bot.scanner import Scanner
from bot.timefilter import TimeWindow


def stored_trips(rows: list[dict]) -> list[Trip]:
    return [
        Trip(**{
            **row, "pickup_address": "", "dropoff_address": "",
            "pickup": Point(*row["pickup"]) if row["pickup"] else None,
            "dropoff": Point(*row["dropoff"]) if row["dropoff"] else None,
        })
        for row in rows
    ]


class RecordedCompany:
    def __init__(self, trips: list[Trip]) -> None:
        self.trips = trips

    async def fetch_own_trips(self, provider_id: int, date_min: str, date_max: str) -> list[Trip]:
        return self.trips


async def replay(path: Path, limit: int) -> Counter:
    counts = Counter()
    source = f"{path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as db:
        for market, payload in db.execute(
            """SELECT markets.payload, observations.payload
               FROM observations JOIN markets ON markets.digest = observations.market_digest
               ORDER BY observations.id DESC LIMIT ?""", (limit,),
        ):
            counts["snapshots"] += 1
            saved = json.loads(zlib.decompress(payload))
            if "drivers" not in saved:
                continue
            counts["with_dispatch"] += 1
            now = datetime.fromisoformat(saved["now"])
            scanner = Scanner(RecordedCompany(stored_trips(saved["own_trips"])))
            scanner.upcoming = stored_trips(json.loads(zlib.decompress(market)))
            dispatch = DispatchSnapshot(
                now.date(), {key: TimeWindow(**value) for key, value in saved["shifts"].items()},
                [Assignment(**row) for row in saved["assignments"]],
                [
                    DriverLocation(
                        row["id"], "", "", Point(**row["point"]) if row["point"] else None,
                        datetime.fromisoformat(row["updated_at"]) if row["updated_at"] else None,
                        row["passenger_limit"], row["wheelchair_spaces"], row.get("car_id", ""),
                    )
                    for row in saved["drivers"]
                ],
                {
                    trip_id: GridTiming(
                        datetime.fromisoformat(row["pickup_deadline"]) if row["pickup_deadline"] else None,
                        datetime.fromisoformat(row["dropoff_eta"]) if row["dropoff_eta"] else None,
                        row["pickup_zone"], row["vehicle"],
                        datetime.fromisoformat(row["pickup_eta"]) if row.get("pickup_eta") else None,
                    )
                    for trip_id, row in saved.get("grid", {}).items()
                },
            )
            preview = RebornPreview(PreviewHistory(path))
            preview.no_work_since = {key: datetime.fromisoformat(value) for key, value in saved["no_work_since"].items()}
            preview.demand = {(hour, x, y): count for hour, x, y, count in saved.get("demand", [])}
            modes = {(mode, driver, zone): enabled for mode, driver, zone, enabled in saved["modes"]}
            if not saved.get("separate_fill"):
                # Ранние снимки содержали только /autofix, который тогда включал поиск окон.
                modes.update({("fill", driver, zone): enabled for (mode, driver, zone), enabled in modes.items()
                              if mode == "autofix"})
            proposals, _ = await preview.driver_proposals(scanner, dispatch, 0, modes, now)
            counts["fill"] += sum(p.replace_trip is None and len(p.trips) == 1 for p in preview.dispatch_proposals.values())
            counts["replacement"] += sum(p.replace_trip is not None for p in preview.dispatch_proposals.values())
            counts["double"] += sum(len(p.trips) == 2 for p in preview.dispatch_proposals.values())
            counts["unresolved_gap"] += sum(value[0] == "разрыв без замены" for value in proposals.values())
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=Path("data/reborn_history.sqlite3"))
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    counts = asyncio.run(replay(args.history, args.limit))
    for key in ("snapshots", "with_dispatch", "fill", "replacement", "double", "unresolved_gap"):
        print(f"{key}={counts[key]}")
