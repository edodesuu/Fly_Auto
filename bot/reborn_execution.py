"""Подтверждение предложений Reborn через адаптер операций."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Protocol

from bot.asm import Assignment
from bot.reborn_planning import DispatchProposal


class DispatchActions(Protocol):
    async def take(self, trip_id: str) -> None: ...

    async def assignments(self, day: date) -> list[Assignment]: ...

    async def assign(
        self, proposal: DispatchProposal, expected: dict[str, Assignment],
    ) -> None: ...


class DispatchExecution:
    def __init__(self, path: Path, actions: DispatchActions) -> None:
        self.path = path
        self.actions = actions
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS operations (
                day TEXT, proposal TEXT, phase TEXT,
                PRIMARY KEY(day, proposal)
            )""")

    def _advance(
        self, day: date, key: str, phase: str, previous: str | None = None,
    ) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            if previous is None:
                db.execute("BEGIN IMMEDIATE")
                current = json.loads(key)
                trip_ids = {*current["trips"], current["replace_trip"]} - {None}
                for (pending_key,) in db.execute(
                    "SELECT proposal FROM operations WHERE day=? AND phase='submitted'", (day.isoformat(),),
                ):
                    pending = json.loads(pending_key)
                    pending_trips = {*pending["trips"], pending["replace_trip"]} - {None}
                    if current["driver_id"] == pending["driver_id"] or trip_ids & pending_trips:
                        return False
                cursor = db.execute(
                    "INSERT OR IGNORE INTO operations VALUES (?, ?, ?)", (day.isoformat(), key, phase),
                )
            else:
                cursor = db.execute(
                    "UPDATE operations SET phase=? WHERE day=? AND proposal=? AND phase=?",
                    (phase, day.isoformat(), key, previous),
                )
            return cursor.rowcount == 1

    async def run(
        self, day: date, proposal: DispatchProposal, enabled: Callable[[], bool],
    ) -> str:
        key = json.dumps(asdict(proposal), sort_keys=True)
        rows = await self._rows(day, proposal)
        if rows is None:
            return "needs_review"
        if proposal.confirmed_by(rows):
            self._advance(day, key, "confirmed", "submitted")
            return "confirmed"
        with closing(sqlite3.connect(self.path)) as db:
            existing = db.execute(
                "SELECT phase FROM operations WHERE day=? AND proposal=?", (day.isoformat(), key),
            ).fetchone()
        if existing is not None:
            return "needs_review" if existing[0] != "confirmed" else "changed"
        if not enabled() or not proposal.trips or not proposal.car_id:
            return "disabled"
        if any(trip in rows and not rows[trip].available for trip in proposal.trips):
            return "changed"
        old = rows.get(proposal.replace_trip) if proposal.replace_trip else None
        if proposal.replace_trip and (
            old is None or old.driver_id != proposal.driver_id or old.car_id != proposal.car_id
            or not old.active or old.on_trip
        ):
            return "changed"
        if not self._advance(day, key, "submitted"):
            return "needs_review"
        try:
            for trip in proposal.trips:
                if trip not in rows:
                    if not enabled():
                        return "needs_review"
                    await self.actions.take(trip)
            fresh = await self._rows(day, proposal)
            if fresh is None or not enabled() or any(
                trip not in fresh or not fresh[trip].available for trip in proposal.trips
            ):
                return "needs_review"
            if old and fresh.get(old.trip_id) != old:
                return "needs_review"
            expected = {trip: fresh[trip] for trip in proposal.trips}
            if old:
                expected[old.trip_id] = old
            await self.actions.assign(proposal, expected)
        except (TimeoutError, OSError):
            # Даже после ошибки запись могла пройти. Сначала сверяем, повтор не отправляем.
            pass
        rows = await self._rows(day, proposal)
        if rows is not None and proposal.confirmed_by(rows):
            self._advance(day, key, "confirmed", "submitted")
            return "confirmed"
        return "needs_review"

    async def _rows(self, day: date, proposal: DispatchProposal) -> dict[str, Assignment] | None:
        relevant = {*proposal.trips, proposal.replace_trip}
        rows = {}
        try:
            for row in await self.actions.assignments(day):
                if row.trip_id in relevant:
                    if row.trip_id in rows:
                        return None
                    rows[row.trip_id] = row
        except (TimeoutError, OSError):
            return None
        return rows

