"""Чтение данных ASM (Access Service Manager) из его базы Oracle — строго только чтение.

ASM — настольная .NET-программа, которая ходит напрямую в Oracle разработчика
(asm.transintel.com:1521). Хост, сервис и логин берём из её конфига, пароль — из .env.
Таблиц логину не видно — только пакеты схемы MTF; данные читаем их функциями-геттерами,
возвращающими курсор (так же делает сам ASM).

Ограничения ради безопасности и малой нагрузки:
- вызываются только функции из белого списка `ALLOWED_GETTERS`, сессия в режиме READ ONLY —
  любая попытка записи внутри пакета упадёт с ORA-01456;
- одно соединение, результаты кэшируются на `CACHE_SECONDS`.
"""

import asyncio
import logging
import re
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import oracledb

from bot.models import Point
from bot.timefilter import TimeWindow

log = logging.getLogger(__name__)

ASM_CONFIG = Path(r"C:\Access Service Manager\ASM.exe.Config")
VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor"
CACHE_SECONDS = 60
GET_CARS = "MTF.PK_CARS.GETCARSLIST"
GET_DRIVERS = "MTF.PK_DRIVERS.GETDRIVERSLIST"
GET_ROUTES = "MTF.PK_ROUTES.GETROUTESONDATE"
# Часы работы водителей компании на день недели даты (START_TIME_1/END_TIME_1…), ~70 строк.
GET_WORKING_TIME = "MTF.PK_DRIVERS.GETDRIVERSWORKINGTIME"
ALLOWED_GETTERS = frozenset({GET_CARS, GET_DRIVERS, GET_ROUTES, GET_WORKING_TIME})
DONE_ROUTE_STATUS = "DO"  # высажен
PICKED_UP_STATUS = "PU"  # пассажир в машине
ON_ROUTE_STATUS = "OR"  # водитель едет к пассажиру
ACTIVE_STATUS = "A"
CONFIRMED_ROUTE_STATUS = "C"


def _init_thick_mode() -> None:
    """Сервер ASM требует шифрования Oracle NNE — оно есть только в thick-режиме с Instant Client.

    Клиент лежит в vendor/instantclient_* (не в git); один раз на процесс.
    """
    if not oracledb.is_thin_mode():
        return
    found = sorted(VENDOR_DIR.glob("instantclient_*"))
    if not found:
        raise RuntimeError(f"Нет Oracle Instant Client в {VENDOR_DIR} (см. CLAUDE.md)")
    oracledb.init_oracle_client(lib_dir=str(found[-1]))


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
    passenger_limit: int = 3
    wheelchair_spaces: int = 0
    car_id: str = ""


@dataclass(frozen=True)
class Assignment:
    """Трип, назначенный водителю в ASM на день."""

    trip_id: str  # как в sentry: STY-9315789-B
    driver_id: str
    route_status: str  # DR, PU, DO, CN…
    active: bool  # не отменён и ещё не выполнен
    canceled: bool = False
    cost: float = 0.0  # Route Cost в ASM
    car_id: str = ""
    actual_pickup: str | None = None

    @property
    def available(self) -> bool:
        return (
            self.active and not self.canceled and not self.driver_id
            and not self.car_id and self.route_status == CONFIRMED_ROUTE_STATUS
        )

    def assigned_to(self, driver_id: str, car_id: str) -> bool:
        return (
            bool(driver_id and car_id) and self.active and not self.canceled
            and self.driver_id == driver_id and self.car_id == car_id
        )

    @property
    def picked_up(self) -> bool:
        return self.route_status == PICKED_UP_STATUS

    @property
    def on_trip(self) -> bool:
        """Трип уже идёт: водитель едет к пассажиру (OR) или везёт его (PU)."""
        return self.active and self.route_status in (PICKED_UP_STATUS, ON_ROUTE_STATUS)

    @property
    def done(self) -> bool:
        """Выполнен: высажен и не отменён."""
        return not self.canceled and not self.active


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

    def __init__(self, conn: AsmConnection, password: str) -> None:
        self._conn_params = conn
        self._password = password
        self._connection: oracledb.Connection | None = None
        self._cache: list[DriverLocation] = []
        self._cache_at = 0.0
        self._company_ids: set[int] = set()
        self._routes: dict[tuple[date, int], tuple[float, list[Assignment]]] = {}
        self._shifts: dict[date, tuple[float, dict[str, TimeWindow]]] = {}
        self._lock = asyncio.Lock()

    def _connect(self) -> oracledb.Connection:
        if self._connection is None or not self._connection.is_healthy():
            self._discard_connection()
            _init_thick_mode()
            p = self._conn_params
            self._connection = oracledb.connect(
                user=p.user,
                password=self._password,
                dsn=oracledb.makedsn(p.host, p.port, service_name=p.service_name),
            )
            log.info("Подключился к базе ASM (read only)")
        return self._connection

    def _discard_connection(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            with suppress(oracledb.Error):
                connection.close()

    def _call(self, getter: str, args: list[Any]) -> list[dict[str, Any]]:
        if getter not in ALLOWED_GETTERS:
            raise ValueError(f"{getter} не в белом списке геттеров ASM")
        try:
            return self._read(getter, args)
        except oracledb.Error as exc:
            error = exc.args[0]
            if (getattr(error, "full_code", "") not in {
                "DPY-4011", "DPI-1010", "DPI-1080", "ORA-03113", "ORA-03114", "ORA-03135",
            } and not (self._connection is not None and not self._connection.is_healthy())):
                raise
            self._discard_connection()
            log.warning("Соединение Oracle ASM оборвалось, повторяю чтение после переподключения")
            return self._read(getter, args)

    def _read(self, getter: str, args: list[Any]) -> list[dict[str, Any]]:
        conn = self._connect()
        with conn.cursor() as cur:
            # Каждый вызов — в своей read-only транзакции; rollback ниже её закрывает.
            cur.execute("SET TRANSACTION READ ONLY")
            try:
                ref = cur.callfunc(getter, oracledb.DB_TYPE_CURSOR, args)
                names = [d[0] for d in ref.description or []]
                rows = [dict(zip(names, row)) for row in ref.fetchall()]
            except oracledb.Error:
                with suppress(oracledb.Error):
                    conn.rollback()
                raise
            conn.rollback()
            return rows

    async def call(self, getter: str, args: list[Any]) -> list[dict[str, Any]]:
        """Вызов геттера в отдельном потоке, чтобы не блокировать бота."""
        async with self._lock:
            return await asyncio.to_thread(self._call, getter, args)

    async def drivers(self) -> list[DriverLocation]:
        """Активные водители с последней локацией их машины; не чаще раза в CACHE_SECONDS."""
        if time.monotonic() - self._cache_at < CACHE_SECONDS:
            return self._cache
        cars = await self.call(GET_CARS, [None])
        drivers = await self.call(GET_DRIVERS, [None, None])
        self._cache = join_drivers(drivers, cars)
        self._company_ids = {int(d["COMPANY_ID"]) for d in drivers if d.get("COMPANY_ID")}
        self._cache_at = time.monotonic()
        return self._cache

    async def assignments(
        self, day: date, *, include_unassigned: bool = False, refresh: bool = False,
    ) -> list[Assignment]:
        """Назначения водителей своей компании на день; не чаще раза в CACHE_SECONDS на компанию.

        Компания обязательно передаётся фильтром — без него геттер отдаёт весь день всех компаний.
        """
        if not self._company_ids:
            await self.drivers()
        result: list[Assignment] = []
        for company_id in sorted(self._company_ids):
            key = (day, company_id)
            cached = self._routes.get(key)
            if refresh or cached is None or time.monotonic() - cached[0] >= CACHE_SECONDS:
                rows = await self.call(GET_ROUTES, [datetime.combine(day, datetime.min.time()), None, company_id])
                cached = (time.monotonic(), parse_assignments(rows, include_unassigned=True))
                self._routes[key] = cached
            result += cached[1]
        return result if include_unassigned else [route for route in result if route.driver_id]

    async def verify_assignment(
        self, day: date, trip_id: str, driver_id: str, car_id: str,
    ) -> Assignment | None:
        """Подтверждает назначение по свежей строке заказа и обоим идентификаторам."""
        if not driver_id or not car_id:
            raise ValueError("Для сверки нужны идентификаторы водителя и машины")
        rows = await self.assignments(day, include_unassigned=True, refresh=True)
        matches = [row for row in rows if row.trip_id == trip_id]
        if len(matches) != 1:
            return None
        route = matches[0]
        if route.assigned_to(driver_id, car_id):
            return route
        return None

    async def shifts(self, day: date) -> dict[str, TimeWindow]:
        """Часы смены водителей (ID → окно) на день; не чаще раза в CACHE_SECONDS."""
        cached = self._shifts.get(day)
        if cached is None or time.monotonic() - cached[0] >= CACHE_SECONDS:
            rows = await self.call(GET_WORKING_TIME, [datetime.combine(day, datetime.min.time())])
            cached = (time.monotonic(), parse_shifts(rows))
            self._shifts[day] = cached
        return cached[1]

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()


def _float(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def join_drivers(drivers: list[dict[str, Any]], cars: list[dict[str, Any]]) -> list[DriverLocation]:
    """Соединяет водителей (GETDRIVERSLIST) с машинами (GETCARSLIST) по CAR_ID."""
    by_car = {c["CAR_ID"]: c for c in cars}
    result = []
    for d in drivers:
        if d.get("STATUS") != ACTIVE_STATUS:
            continue
        car = by_car.get(d.get("CAR_ID"), {})
        lat, lon = _float(car.get("LAST_KNOWN_LAT")), _float(car.get("LAST_KNOWN_LON"))
        result.append(DriverLocation(
            driver_id=str(d["DRIVER_ID"]),
            name=f"{d.get('LAST_NAME') or ''}, {d.get('FIRST_NAME') or ''}".strip(", "),
            vehicle=str(car.get("INV_NR") or d.get("INV_NR") or ""),
            point=Point(lat, lon) if lat is not None and lon is not None else None,
            updated_at=car.get("LAST_KNOWN_LAT_LON_UPD_DT"),
            passenger_limit=min(5, int(car.get("PASSENGER_CNT") or 0)),
            wheelchair_spaces=int(car.get("WHEELCAIR_CNT") or 0),
            car_id=str(car.get("CAR_ID") or ""),
        ))
    return result


def parse_assignments(
    rows: list[dict[str, Any]], *, include_unassigned: bool = False,
) -> list[Assignment]:
    """Строки GETROUTESONDATE → назначения."""
    return [
        Assignment(
            trip_id=str(r["TRIP_ID"]),
            driver_id=str(r.get("DRIVER_ID") or ""),
            route_status=str(r.get("ROUTE_ST") or ""),
            active=r.get("FLAG_CANCEL") != "Y" and r.get("FLAG_FINISH") != "Y"
            and r.get("ROUTE_ST") != DONE_ROUTE_STATUS,
            canceled=r.get("FLAG_CANCEL") == "Y",
            cost=_float(r.get("COST")) or 0.0,
            car_id=str(r.get("CAR_ID") or ""),
            actual_pickup=r["PICK_UP"].isoformat(" ") if isinstance(r.get("PICK_UP"), datetime) else None,
        )
        for r in rows
        if r.get("TRIP_ID") and (include_unassigned or r.get("DRIVER_ID"))
    ]


def find_driver(drivers: list[DriverLocation], query: str) -> list[DriverLocation]:
    """Водители, у которых имя или фамилия начинается с query (без учёта регистра)."""
    q = query.strip().lower()
    return [d for d in drivers if any(part.startswith(q) for part in re.split(r"[\s,]+", d.name.lower()))]


def _shift_part(start: Any, end: Any) -> tuple[str, str] | None:
    """Интервал «HH:MM»–«HH:MM»; пустой и 00:00–00:00 — нет интервала."""
    if not start or not end or (start == end == "00:00"):
        return None
    return str(start)[:5], str(end)[:5]


def parse_shifts(rows: list[dict[str, Any]]) -> dict[str, TimeWindow]:
    """Строки GETDRIVERSWORKINGTIME → окно смены водителя (два интервала дня — от начала первого
    до конца последнего). Водителей без часов на этот день нет в результате."""
    result: dict[str, TimeWindow] = {}
    for r in rows:
        parts = [p for p in (_shift_part(r.get("START_TIME_1"), r.get("END_TIME_1")),
                             _shift_part(r.get("START_TIME_2"), r.get("END_TIME_2"))) if p]
        if r.get("DRIVER_ID") is None or not parts:
            continue
        result[str(r["DRIVER_ID"])] = TimeWindow(parts[0][0], parts[-1][1])
    return result
