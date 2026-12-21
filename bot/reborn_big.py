"""Очередь кандидатов /big и защита от повторного взятия после сбоя."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path

from bot.asm import AsmClient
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
                    "SELECT trip_id FROM big_queue WHERE status = 'candidate' ORDER BY pickup_at, pay DESC, trip_id"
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

    def confirm(self, confirmed_ids: set[str]) -> bool:
        """Закрывает попытки по подтверждённым идентификаторам поездок."""
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.executemany(
                "UPDATE big_queue SET status = 'confirmed' WHERE trip_id = ? AND status = 'submitted'",
                ((trip_id,) for trip_id in confirmed_ids),
            )
            return result.rowcount > 0

    def has_pending_attempt(self) -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM big_queue WHERE status = 'submitted' LIMIT 1").fetchone() is not None

    async def reconcile_asm(self, asm: AsmClient) -> None:
        with closing(sqlite3.connect(self.path)) as db:
            pending = db.execute(
                "SELECT trip_id, pickup_at FROM big_queue WHERE status = 'submitted'"
            ).fetchall()
        for trip_id, pickup_at in pending:
            rows = await asm.assignments(date.fromisoformat(pickup_at[:10]), include_unassigned=True)
            matches = [row for row in rows if row.trip_id == trip_id]
            if len(matches) == 1 and (matches[0].available or bool(matches[0].driver_id)):
                if not self.confirm({trip_id}):
                    continue
                if matches[0].available:
                    log.info("/big: %s зачислен в Confirmed в ASM", trip_id)
                else:
                    log.info("/big: %s найден в ASM уже с водителем (статус %s)", trip_id, matches[0].route_status)

    async def take_one(
        self, scanner: Scanner, provider_id: int, candidates: tuple[str, ...],
        *, enabled: Callable[[], bool], asm: AsmClient,
    ) -> None:
        if not candidates and not self.has_pending_attempt():
            return
        await self.reconcile_asm(asm)
        if self.has_pending_attempt():
            return
        if not candidates or not enabled():
            return
        owned = {trip.trip_id for trip in await scanner.own_trips(provider_id)}
        eligible = set(candidates) - owned
        if not eligible or not enabled():
            return
        trip_id = None
        process = await asyncio.create_subprocess_exec(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File",
            str(Path(__file__).with_name("take_trip.ps1")),
            "-Candidates", ",".join(candidate for candidate in candidates if candidate in eligible),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        assert process.stdout is not None
        try:
            async with asyncio.timeout(25):
                prefix, _, reported = (await process.stdout.readline()).strip().partition(b" ")
                trip_id = reported.decode("ascii", errors="replace")
                if prefix == b"reloaded":
                    log.info("/big: обновлена вкладка Marketplace, повторим проверку в следующем скане")
                    return
                if prefix != b"ready" or trip_id not in eligible:
                    log.warning("/big: подходящие строки сейчас недоступны в открытой таблице Firefox")
                    return
                if not enabled() or not self.mark_submitted(trip_id):
                    return
                await process.communicate(b"agree\n")
                log.info("/big: отправлено взятие %s, ждём появления в ASM", trip_id)
        except TimeoutError:
            log.warning("/big: истекло время операции Sentry (%s)", trip_id or "подготовка")
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
