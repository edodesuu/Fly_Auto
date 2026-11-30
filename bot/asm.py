"""Чтение данных ASM (Access Service Manager) из его базы Oracle — строго только чтение.

ASM — настольная .NET-программа, которая ходит напрямую в Oracle разработчика
(asm.transintel.com:1521). Хост, сервис и логин берём из её конфига, пароль — из .env.

Ограничения ради безопасности и малой нагрузки:
- выполняются только SELECT (проверка в `_select`), сессия в режиме READ ONLY;
- одно соединение, результаты кэшируются на `CACHE_SECONDS`.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import oracledb

from bot.models import Point

log = logging.getLogger(__name__)

ASM_CONFIG = Path(r"C:\Access Service Manager\ASM.exe.Config")
CACHE_SECONDS = 60
# Запрос локаций водителей: заполняется после разведки схемы (scripts/asm_discover.py).
# Должен вернуть колонки DRIVER_ID, DRIVER_NAME, VEHICLE, LAT, LON, UPDATED_AT.
ASM_DRIVERS_SQL: str | None = None
_SELECT_ONLY = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


@dataclass(frozen=True)
class AsmConnection:
    host: str
    port: int
    service_name: str
    user: str


@dataclass(frozen=True)
class DriverLocation:
    driver_id: str
    name: str  # «ФАМИЛИЯ, ИМЯ», как в ASM
    vehicle: str
    point: Point | None
    updated_at: datetime | None


def read_asm_config(path: Path = ASM_CONFIG) -> AsmConnection:
    """Параметры подключения из ASM.exe.Config (первый сервер)."""
    text = path.read_text(encoding="utf-8", errors="replace")

    def value(key: str) -> str:
        m = re.search(rf'key="{key}"\s+value="([^"]*)"', text)
        if not m or not m.group(1):
            raise RuntimeError(f"В {path} нет {key}")
        return m.group(1)

    return AsmConnection(value("Host_1"), int(value("Port_1")), value("ServiceName_1"), value("UserName"))


class AsmClient:
    """Ленивое read-only соединение с базой ASM и кэш локаций водителей."""

    def __init__(self, conn: AsmConnection, password: str, drivers_sql: str | None) -> None:
        self._conn_params = conn
        self._password = password
        self._drivers_sql = drivers_sql
        self._connection: oracledb.Connection | None = None
        self._cache: list[DriverLocation] = []
        self._cache_at = 0.0
        self._lock = asyncio.Lock()

    def _connect(self) -> oracledb.Connection:
        if self._connection is None or not self._connection.is_healthy():
            p = self._conn_params
            self._connection = oracledb.connect(
                user=p.user,
                password=self._password,
                dsn=oracledb.makedsn(p.host, p.port, service_name=p.service_name),
            )
            with self._connection.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
            log.info("Подключился к базе ASM (read only)")
        return self._connection

    def _select(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if not _SELECT_ONLY.match(sql):
            raise ValueError("В базу ASM разрешены только SELECT")
        with self._connect().cursor() as cur:
            cur.execute(sql, params or {})
            names = [d[0] for d in cur.description or []]
            return [dict(zip(names, row)) for row in cur.fetchall()]

    async def select(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """SELECT в отдельном потоке, чтобы не блокировать бота."""
        async with self._lock:
            return await asyncio.to_thread(self._select, sql, params)

    async def drivers(self) -> list[DriverLocation]:
        """Водители с последней известной локацией; не чаще раза в CACHE_SECONDS."""
        if not self._drivers_sql:
            raise RuntimeError("Запрос локаций водителей ещё не настроен (ASM_DRIVERS_SQL)")
        if time.monotonic() - self._cache_at < CACHE_SECONDS:
            return self._cache
        rows = await self.select(self._drivers_sql)
        self._cache = [_driver(r) for r in rows]
        self._cache_at = time.monotonic()
        return self._cache

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()


def _driver(row: dict[str, Any]) -> DriverLocation:
    """Строка запроса с колонками DRIVER_ID, DRIVER_NAME, VEHICLE, LAT, LON, UPDATED_AT."""
    lat, lon = row.get("LAT"), row.get("LON")
    point = Point(float(lat), float(lon)) if lat and lon else None
    return DriverLocation(
        driver_id=str(row.get("DRIVER_ID", "")),
        name=str(row.get("DRIVER_NAME") or ""),
        vehicle=str(row.get("VEHICLE") or ""),
        point=point,
        updated_at=row.get("UPDATED_AT"),
    )


def find_driver(drivers: list[DriverLocation], query: str) -> list[DriverLocation]:
    """Водители, у которых имя или фамилия начинается с query (без учёта регистра)."""
    q = query.strip().lower()
    return [d for d in drivers if any(part.startswith(q) for part in re.split(r"[\s,]+", d.name.lower()))]
