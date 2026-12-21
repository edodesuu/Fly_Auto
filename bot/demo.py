"""Демо Reborn на вымышленных поездках. Запуск: python -m bot.demo."""

import argparse
import asyncio
import os
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import BotCommand, Message

from bot.access import AllowListMiddleware
from bot.asm import Assignment, DriverLocation
from bot.models import Point, Trip
from bot.reborn_big import BigQueue
from bot.reborn_execution import DispatchExecution
from bot.reborn_handlers import COMMANDS, RebornSettings, router as settings_router
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchProposal, DispatchSnapshot, RebornPreview
from bot.scanner import Scanner
from bot.timefilter import TimeWindow

DEMO_DAY = datetime(2026, 11, 30, 10)
BROOKLYN = Point(40.66, -73.95)


class DemoWorld:
    def __init__(self, now: datetime, scenario: str) -> None:
        self.now = now
        self.market: dict[str, Trip] = {}
        self.owned: dict[str, Trip] = {}
        self.routes: dict[str, Assignment] = {}
        self.driver = DriverLocation("demo-driver", "Демо Водитель", "DEMO-1", BROOKLYN, now,
                                     car_id="demo-car")
        self.taken = 0
        self.assigned = 0

        def trip(number: int, minutes: int, pay: float, pickup: Point = BROOKLYN) -> Trip:
            return Trip(
                number, f"DEMO-{number}", (now + timedelta(minutes=minutes)).isoformat(" "),
                "Kings", "Kings", "", "", pickup, pickup, 2, pay, 1, "",
            )

        if scenario == "fix":
            old = trip(1, 5, 50, Point(40.91, -73.85))
            self.owned[old.trip_id] = old
            self.routes[old.trip_id] = Assignment(
                old.trip_id, self.driver.driver_id, "DR", True, cost=old.pay, car_id=self.driver.car_id,
            )
            self.market["DEMO-2"] = trip(2, 15, 38)
        elif scenario == "double":
            self.market = {item.trip_id: item for item in (trip(1, 15, 33), trip(2, 27, 32))}
        elif scenario == "fill":
            available = trip(1, 20, 44)
            self.owned[available.trip_id] = available
            self.routes[available.trip_id] = Assignment(available.trip_id, "", "C", True, cost=available.pay)
        else:
            self.market["DEMO-1"] = trip(1, 20, 44)

    async def drivers(self) -> list[DriverLocation]:
        return [self.driver]

    async def fetch_own_trips(self, provider_id: int, date_min: str, date_max: str) -> list[Trip]:
        return [t for t in self.owned.values() if date_min <= t.pickup_at[:10] <= date_max]

    async def fetch_marketplace(self, date_min: str, date_max: str) -> list[Trip]:
        return list(self.market.values())

    async def assignments(
        self, day: date, *, include_unassigned: bool = True, refresh: bool = False,
    ) -> list[Assignment]:
        if day != self.now.date():
            return []
        return [route for route in self.routes.values() if include_unassigned or route.driver_id]

    async def take(self, trip_id: str) -> None:
        trip = self.market.pop(trip_id, None)
        if trip is None:
            raise OSError("Трип ушёл с демо-биржи")
        self.taken += 1
        self.owned[trip_id] = trip
        self.routes[trip_id] = Assignment(trip_id, "", "C", True, cost=trip.pay)

    async def assign(self, proposal: DispatchProposal, expected: dict[str, Assignment]) -> None:
        if any(self.routes.get(trip_id) != route for trip_id, route in expected.items()):
            raise OSError("Назначение изменилось")
        updates = {
            trip: replace(self.routes[trip], driver_id=proposal.driver_id, car_id=proposal.car_id,
                          route_status="DR")
            for trip in proposal.trips
        }
        if proposal.replace_trip:
            old = expected[proposal.replace_trip]
            updates[old.trip_id] = replace(old, driver_id="", car_id="", route_status="C")
        self.routes.update(updates)
        self.assigned += 1


async def run_scenario(
    path: Path, scenario: str, *,
    read_modes: Callable[[], dict[tuple[str, str, str], bool]] | None = None,
) -> str:
    settings = RebornSettings(path / "settings.sqlite3")
    world = DemoWorld(DEMO_DAY, scenario)
    if read_modes is None:
        if scenario == "double":
            settings.set("double", world.driver.driver_id, "", True)
        else:
            mode = {"big": "big", "fill": "fill", "fix": "autofix"}[scenario]
            settings.set(mode, "", "", True)
    snapshot = read_modes or settings.snapshot
    modes = snapshot()
    scanner = Scanner(world)
    scanner.upcoming = await world.fetch_marketplace("", "")
    planner = RebornPreview(PreviewHistory(path / "history.sqlite3"))
    shift = {world.driver.driver_id: TimeWindow("08:00", "18:00")}
    dispatch = DispatchSnapshot(world.now.date(), shift, await world.assignments(world.now.date()),
                                await world.drivers())
    if scenario == "big":
        queue = BigQueue(path / "big.sqlite3")
        candidates = queue.reconcile(scanner.upcoming, enabled=modes.get(("big", "", ""), False))
        if candidates and snapshot().get(("big", "", ""), False) and queue.mark_submitted(candidates[0]):
            await world.take(candidates[0])
            own = await scanner.own_trips(0, refresh=True, day=world.now.date())
            queue.confirm({trip.trip_id for trip in own})
        result = "confirmed" if world.taken and not queue.has_pending_attempt() else "нет взятия"
    else:
        await planner.driver_proposals(scanner, dispatch, 0, modes, world.now)
        execution = DispatchExecution(path / "operations.sqlite3", world)
        result = "нет предложения"
        if proposal := planner.dispatch_proposals.get(world.driver.driver_id):
            def enabled() -> bool:
                return snapshot() == modes

            result = await execution.run(world.now.date(), proposal, enabled)
            if result == "confirmed":
                repeat = await execution.run(world.now.date(), proposal, enabled)
                if repeat != "confirmed" or world.assigned != 1:
                    raise RuntimeError("Повтор демо-цикла изменил назначения")
    if read_modes is None and result != "confirmed":
        raise RuntimeError(f"Демо {scenario}: {result}")
    assignments = ", ".join(f"{r.trip_id} -> {r.car_id or 'Confirmed'}" for r in world.routes.values())
    return f"{scenario} · {result} · взято {world.taken}, назначений {world.assigned}\n{assignments}".rstrip()


def demo_dispatcher(path: Path, allowed: set[int]) -> Dispatcher:
    settings = RebornSettings(path / "settings.sqlite3")
    world = DemoWorld(DEMO_DAY, "fix")
    dispatcher = Dispatcher(asm=world, sentry=world, provider_id=0, reborn_settings=settings, driver_choices={})
    middleware = AllowListMiddleware(allowed)
    dispatcher.message.outer_middleware(middleware)
    dispatcher.callback_query.outer_middleware(middleware)
    router = Router()
    lock = asyncio.Lock()

    @router.message(Command("demo"))
    async def demo(message: Message) -> None:
        scenario = (message.text or "").partition(" ")[2].strip().lower()
        if scenario not in {"big", "fill", "fix", "double"}:
            await message.answer(
                "/demo big|fill|fix|double\n"
                "Включите режим перед запуском: /big on, /fill on, /autofix on "
                "или /double Демо on."
            )
            return
        async with lock:
            with TemporaryDirectory(dir=path, prefix="scenario-") as work:
                await message.answer(await run_scenario(Path(work), scenario, read_modes=settings.snapshot))

    dispatcher.include_routers(router, settings_router)
    return dispatcher


async def telegram() -> None:
    token = os.environ["REBORN_DEMO_BOT_TOKEN"]
    allowed = {int(value) for value in os.environ["REBORN_DEMO_USER_IDS"].split(",") if value.strip()}
    if not allowed:
        raise ValueError("Укажите REBORN_DEMO_USER_IDS")
    with TemporaryDirectory(prefix="reborn-telegram-") as root:
        dispatcher = demo_dispatcher(Path(root), allowed)
        async with Bot(token) as bot:
            commands = [cmd for cmd in COMMANDS if cmd.command not in {"statistics", "profit", "token"}]
            await bot.set_my_commands([BotCommand(command="demo", description="Запустить демо-сценарий"), *commands])
            await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram", action="store_true", help="Запустить Telegram-демо с отдельным токеном")
    args = parser.parse_args()
    if args.telegram:
        await telegram()
        return
    sys.stdout.reconfigure(encoding="utf-8")
    for scenario in ("big", "fill", "fix", "double"):
        with TemporaryDirectory(prefix="reborn-demo-") as work:
            print(await run_scenario(Path(work), scenario))


if __name__ == "__main__":
    asyncio.run(main())
