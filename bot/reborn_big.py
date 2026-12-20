"""Очередь кандидатов /big и защита от повторного взятия после сбоя."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from bot.models import Trip
from bot.rules import is_big
from bot.scanner import Scanner

log = logging.getLogger(__name__)


class BigQueue:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS big_queue (
                trip_id TEXT PRIMARY KEY, pickup_at TEXT NOT NULL, pay REAL NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('candidate', 'submitted', 'confirmed'))
            )""")

    def reconcile(self, market: list[Trip], *, enabled: bool) -> tuple[str, ...]:
        """Обновляет кандидатов из успешного скана и сохраняет незавершённые операции."""
        candidates = {
            trip.trip_id: (trip.pickup_at, trip.pay)
            for trip in market if enabled and is_big(trip)
        }
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM big_queue WHERE status = 'candidate'")
            db.executemany(
                "INSERT OR IGNORE INTO big_queue VALUES (?, ?, ?, 'candidate')",
                ((trip_id, *details) for trip_id, details in candidates.items()),
            )
            return tuple(
                trip_id for (trip_id,) in db.execute(
                    "SELECT trip_id FROM big_queue WHERE status = 'candidate' ORDER BY trip_id"
                )
            )

    def mark_submitted(self, trip_id: str) -> bool:
        """Резервирует единственную попытку до отправки действия в Sentry."""
        with closing(sqlite3.connect(self.path)) as db, db:
            cursor = db.execute(
                """UPDATE big_queue SET status = 'submitted' WHERE trip_id = ? AND status = 'candidate'
                   AND NOT EXISTS (SELECT 1 FROM big_queue WHERE status = 'submitted')""",
                (trip_id,),
            )
            return cursor.rowcount == 1

    def confirm(self, owned_ids: set[str]) -> None:
        """Закрывает попытки только по свежему списку поездок компании."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "UPDATE big_queue SET status = 'confirmed' WHERE trip_id = ? AND status = 'submitted'",
                ((trip_id,) for trip_id in owned_ids),
            )

    def has_pending_attempt(self) -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM big_queue WHERE status = 'submitted' LIMIT 1").fetchone() is not None

    async def take_one(
        self, scanner: Scanner, provider_id: int, candidates: tuple[str, ...],
        *, enabled: Callable[[], bool],
    ) -> None:
        if not candidates and not self.has_pending_attempt():
            return
        owned = {trip.trip_id for trip in await scanner.own_trips(provider_id, refresh=True)}
        self.confirm(owned)
        if self.has_pending_attempt():
            return
        trip_id = next((candidate for candidate in candidates if candidate not in owned), None)
        if trip_id is None or not enabled():
            return
        process = await asyncio.create_subprocess_exec(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-File",
            str(Path(__file__).with_name("take_trip.ps1")), trip_id,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        assert process.stdout is not None
        try:
            async with asyncio.timeout(25):
                if (await process.stdout.readline()).strip() != b"ready":
                    return
                if not enabled() or not self.mark_submitted(trip_id):
                    return
                await process.communicate(b"agree\n")
                log.info("/big: попытка %s требует сверки со списком поездок компании", trip_id)
        except TimeoutError:
            log.warning("/big: истекло время операции Sentry для %s", trip_id)
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
