"""Клиент gRPC-web API portal.triplink.ai (api-dashboard.triplink.ai) — свободные трипы для /steal."""

import asyncio
import logging
from dataclasses import dataclass

import aiohttp

from bot import protobuf as pb

log = logging.getLogger(__name__)

ORIGIN = "https://api-dashboard.triplink.ai"
PORTAL = "https://portal.triplink.ai"
PER_PAGE = 100
MAX_PAGES = 20
# TripGetRequest.sort_by = PICKUP_TIME, sort_type = по возрастанию (как в портале).
SORT_PICKUP_TIME = 2
SORT_ASC = 1
STATUS_AVAILABLE = 1
# gRPC: 16 — UNAUTHENTICATED, 7 — PERMISSION_DENIED.
AUTH_CODES = frozenset({"16", "7"})
# Деталей трипа (телефон, мили) запрашиваем параллельно не больше стольких.
DETAILS_CONCURRENCY = 5


class TriplinkError(Exception):
    """Ошибка обращения к triplink."""


class TriplinkAuthError(TriplinkError):
    """Токен отклонён или войти не удалось."""


@dataclass
class TriplinkTrip:
    """Трип диспетчерской triplink; время — нью-йоркское строкой `YYYY-MM-DD HH:MM:SS`."""

    trip_id: str
    pu_time: str
    do_time: str
    pu_address: str
    do_address: str
    pax_name: str
    status: int
    rate: str
    miles: float | None = None
    phone: str = ""


def _stop(fields: pb.Fields) -> tuple[str, str]:
    """Адрес и плановое время остановки (models.v1.Stop)."""
    place = pb.message(fields, 3)
    return pb.text(place, 2), pb.text(fields, 4)


def parse_list_trip(data: bytes) -> TriplinkTrip:
    """Трип из TripGetResponse.trips."""
    f = pb.decode(data)
    pu_address, pu_time = _stop(pb.message(f, 13))
    do_address, do_time = _stop(pb.message(f, 14))
    customer = pb.message(f, 25)
    name = " ".join(x for x in (pb.text(customer, 1), pb.text(customer, 2), pb.text(customer, 3)) if x)
    return TriplinkTrip(
        trip_id=pb.text(f, 1),
        pu_time=pu_time,
        do_time=do_time,
        pu_address=pu_address,
        do_address=do_address,
        pax_name=name,
        status=pb.number(f, 12),
        rate=pb.text(f, 27),
    )


def parse_details(data: bytes) -> tuple[float | None, str]:
    """Мили и телефон пассажира из TripRetrieveResponse (телефон по умолчанию — первым)."""
    f = pb.decode(data)
    trip = pb.message(f, 1)
    miles = pb.double(trip, 7) if trip.get(7) else None
    phones = pb.messages(f, 5)
    phones.sort(key=lambda p: pb.number(p, 5), reverse=True)
    return miles, (pb.text(phones[0], 2) if phones else "")


def trip_get_request(date: str, page: int) -> bytes:
    """TripGetRequest: все трипы дня, по времени pickup."""
    return pb.encode([(1, page), (2, PER_PAGE), (9, date), (10, date),
                      (22, SORT_PICKUP_TIME), (23, SORT_ASC)])


class TriplinkClient:
    """Входит по email/паролю и читает диспетчерскую; при отказе токена один раз перелогинивается."""

    def __init__(self, login: str | None, password: str | None, token: str | None = None) -> None:
        self._login = login
        self._password = password
        self._token = token
        self._fleet_id: str | None = None
        self._details: dict[str, tuple[float | None, str]] = {}
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))

    async def close(self) -> None:
        await self._session.close()

    async def _post(self, method: str, payload: bytes, auth: bool = True) -> bytes:
        headers = {
            "content-type": "application/grpc-web+proto",
            "x-grpc-web": "1",
            "origin": PORTAL,
            "referer": PORTAL + "/",
        }
        if auth:
            headers["authorization"] = f"Bearer {self._token}"
            if self._fleet_id:
                headers["fleet_id"] = self._fleet_id
        async with self._session.post(f"{ORIGIN}/{method}", data=pb.grpc_web_frame(payload),
                                      headers=headers) as r:
            body = await r.read()
            status = r.headers.get("grpc-status") or ""
            message = r.headers.get("grpc-message") or ""
            if r.status in (401, 403):
                raise TriplinkAuthError(f"triplink: {r.status}")
            if r.status != 200:
                raise TriplinkError(f"triplink ответил {r.status} {r.reason}")
        reply, trailers = pb.parse_grpc_web(body)
        status = trailers.get("grpc-status", status) or "0"
        if status in AUTH_CODES:
            raise TriplinkAuthError(f"triplink: {trailers.get('grpc-message', message)}")
        if status != "0":
            raise TriplinkError(f"triplink {method}: grpc {status} {trailers.get('grpc-message', message)}")
        return reply

    async def login(self) -> None:
        """AuthService.SignInSendCode с email и паролем; токен приходит сразу, если код не нужен."""
        if not (self._login and self._password):
            raise TriplinkAuthError("нет TRIPAI_LOGIN/TRIPAI_PASSWD для входа в triplink")
        reply = await self._post("services.v1.AuthService/SignInSendCode",
                                 pb.encode([(1, self._login), (2, self._password)]), auth=False)
        token = pb.text(pb.decode(reply), 1)
        if not token:
            raise TriplinkAuthError("triplink прислал код подтверждения вместо токена — вход без кода невозможен")
        self._token = token
        self._fleet_id = None
        log.info("Вошёл в triplink")

    async def _ensure_session(self) -> None:
        if self._token is None:
            await self.login()
        if self._fleet_id is None:
            user = pb.message(pb.decode(await self._post("services.v1.UserService/GetMyUser", b"")), 1)
            fleets = pb.messages(user, 12)
            if not fleets:
                raise TriplinkError("у пользователя triplink нет парка (fleet)")
            self._fleet_id = pb.text(fleets[0], 2)

    async def _call(self, method: str, payload: bytes) -> bytes:
        for attempt in range(2):
            try:
                await self._ensure_session()
                return await self._post(method, payload)
            except TriplinkAuthError:
                if attempt or not self._password:
                    raise
                log.warning("Токен triplink отклонён, перезахожу")
                self._token = None
        raise TriplinkAuthError("triplink: не удалось войти")

    async def trips(self, date: str, until: str) -> list[TriplinkTrip]:
        """Все трипы дня с pickup не позже `until`, по времени pickup."""
        trips: list[TriplinkTrip] = []
        for page in range(1, MAX_PAGES + 1):
            reply = await self._call("services.v1.TripsService/TripGet", trip_get_request(date, page))
            batch = [parse_list_trip(x) for x in pb.decode(reply).get(1, []) if isinstance(x, bytes)]
            trips += batch
            if len(batch) < PER_PAGE or (batch and batch[-1].pu_time > until):
                break
        return [t for t in trips if t.pu_time <= until]

    async def fill_details(self, trips: list[TriplinkTrip]) -> None:
        """Дописывает мили и телефон из TripRetrieve (с кэшем по trip_id)."""
        limit = asyncio.Semaphore(DETAILS_CONCURRENCY)

        async def one(t: TriplinkTrip) -> None:
            if t.trip_id not in self._details:
                async with limit:
                    reply = await self._call("services.v1.TripsService/TripRetrieve",
                                             pb.encode([(1, t.trip_id)]))
                self._details[t.trip_id] = parse_details(reply)
            t.miles, t.phone = self._details[t.trip_id]

        await asyncio.gather(*(one(t) for t in trips))
