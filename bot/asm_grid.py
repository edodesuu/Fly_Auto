"""Чтение LPU, зон и ETA из открытой таблицы ASM."""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GridTiming:
    pickup_deadline: datetime | None = None
    dropoff_eta: datetime | None = None
    pickup_zone: str = ""
    vehicle: str = ""
    pickup_eta: datetime | None = None


def _time(value: str, day: date, *, require_date: bool = False) -> datetime | None:
    if not value or ":" not in value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        stamp = None
        formats = ["%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M %p",
                   "%m/%d/%Y %I:%M:%S %p"]
        if not require_date:
            formats.extend(("%H:%M", "%H:%M:%S", "%I:%M %p"))
        for pattern in formats:
            try:
                stamp = datetime.strptime(value, pattern)
                if "%Y" not in pattern:
                    stamp = datetime.combine(day, stamp.time())
                break
            except ValueError:
                continue
    if stamp is None or stamp.tzinfo is not None or stamp.date() != day:
        return None
    return stamp


def parse_grid(rows: list[dict[str, str]], day: date) -> dict[str, GridTiming]:
    result = {}
    ambiguous = set()
    for row in rows:
        trip_id = row["trip_id"]
        timing = GridTiming(
            pickup_deadline=_time(row.get("LPU", ""), day),
            dropoff_eta=_time(row.get("AA Est. DO Time", ""), day, require_date=True),
            pickup_zone=row.get("PU Zone", "").strip().casefold(),
            vehicle=row.get("Veh#", "").strip().casefold(),
            pickup_eta=_time(row.get("AA Est. PU Time", ""), day, require_date=True),
        )
        if trip_id in result and result[trip_id] != timing:
            ambiguous.add(trip_id)
        result[trip_id] = timing
    return {trip_id: timing for trip_id, timing in result.items() if trip_id not in ambiguous}


async def _read_rows(*args: str) -> list[dict[str, str]]:
    script = Path(__file__).with_name("read_asm_grid.ps1")
    try:
        process = await asyncio.create_subprocess_exec(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
            "-File", str(script), *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(30):
                output, _ = await process.communicate()
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        if process.returncode == 0:
            rows = json.loads(output)
            if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
                return rows
    except (OSError, ValueError):
        pass
    raise OSError("Не удалось прочитать открытое окно ASM")


async def read_grid(day: date) -> dict[str, GridTiming]:
    try:
        return parse_grid(await _read_rows(), day)
    except (OSError, KeyError, TypeError):
        log.warning("Не удалось прочитать LPU и ETA из открытой таблицы ASM")
        return {}


def match_driver_picker(rows: list[dict[str, str]], vehicle: str, driver: str) -> bool:
    def name_parts(value: str) -> list[str]:
        return re.findall(r"\w+", value.casefold())

    car = vehicle.strip().casefold()
    name = name_parts(driver)
    if not car or not name:
        return False
    matches = [
        row for row in rows
        if row.get("Car #", "").strip().casefold() == car
        and name_parts(row.get("Driver Name", "")) == name
    ]
    return len(matches) == 1


async def read_driver_picker(trip_id: str | None = None) -> list[dict[str, str]]:
    args = ("-TripId", trip_id) if trip_id else ()
    return await _read_rows("-DriverPicker", *args)
