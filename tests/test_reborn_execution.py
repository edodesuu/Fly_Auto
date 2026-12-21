import asyncio
from dataclasses import replace

from aiogram import Bot
from aiogram.methods import SendMessage
from aiogram.types import Update

from bot.asm import Assignment
from bot.demo import DEMO_DAY, DemoWorld, demo_dispatcher, run_scenario
from bot.reborn_execution import DispatchExecution
from bot.reborn_handlers import RebornSettings
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchProposal, DispatchSnapshot, RebornPreview
from bot.scanner import Scanner
from bot.timefilter import TimeWindow
from scripts.replay_reborn import replay


def test_demo_cycle_and_independent_modes(tmp_path):
    async def check():
        for scenario in ("big", "fill", "fix", "double"):
            path = tmp_path / scenario
            assert "confirmed" in await run_scenario(path, scenario)
        path = tmp_path / "off"
        settings = RebornSettings(path / "settings.sqlite3")
        for scenario in ("big", "fill", "fix", "double"):
            assert "назначений 0" in await run_scenario(path, scenario, read_modes=settings.snapshot)
        settings.set("fill", "", "", True)
        settings.set("lock", "demo-driver", "qn", True)
        assert "нет предложения" in await run_scenario(path, "fill", read_modes=settings.snapshot)

    asyncio.run(check())


def test_timeout_after_assign_is_confirmed_without_repeating(tmp_path):
    class TimeoutAfterAssignment(DemoWorld):
        async def assign(self, proposal, expected):
            await super().assign(proposal, expected)
            raise TimeoutError

    async def check():
        world = TimeoutAfterAssignment(DEMO_DAY, "fix")
        proposal = DispatchProposal("demo-driver", "demo-car", ("DEMO-2",), "DEMO-1")
        path = tmp_path / "operations.sqlite3"
        executor = DispatchExecution(path, world)
        assert await executor.run(DEMO_DAY.date(), proposal, lambda: True) == "confirmed"
        assert await DispatchExecution(path, world).run(DEMO_DAY.date(), proposal, lambda: True) == "confirmed"
        assert world.assigned == world.taken == 1
        assert world.routes["DEMO-1"].available

    asyncio.run(check())


def test_partial_double_keeps_the_old_route_and_blocks_automatic_resubmission(tmp_path):
    class LostSecondTrip(DemoWorld):
        async def take(self, trip_id):
            if trip_id == "DEMO-3":
                raise OSError("Трип уже взяла другая компания")
            await super().take(trip_id)

    async def check():
        world = LostSecondTrip(DEMO_DAY, "fix")
        proposal = DispatchProposal("demo-driver", "demo-car", ("DEMO-2", "DEMO-3"), "DEMO-1")
        path = tmp_path / "operations.sqlite3"
        executor = DispatchExecution(path, world)
        assert await executor.run(DEMO_DAY.date(), proposal, lambda: True) == "needs_review"
        executor = DispatchExecution(path, world)
        assert await executor.run(DEMO_DAY.date(), proposal, lambda: True) == "needs_review"
        shorter = replace(proposal, trips=("DEMO-2",))
        assert await executor.run(DEMO_DAY.date(), shorter, lambda: True) == "needs_review"
        assert world.taken == 1 and world.assigned == 0
        assert world.routes["DEMO-1"].driver_id == "demo-driver"
        assert world.routes["DEMO-2"].available

    asyncio.run(check())


def test_trip_taken_by_another_driver_is_skipped(tmp_path):
    async def check():
        world = DemoWorld(DEMO_DAY, "fill")
        world.routes["DEMO-1"] = Assignment("DEMO-1", "other", "DR", True, car_id="other-car")
        proposal = DispatchProposal("demo-driver", "demo-car", ("DEMO-1",))
        executor = DispatchExecution(tmp_path / "operations.sqlite3", world)
        assert await executor.run(DEMO_DAY.date(), proposal, lambda: True) == "changed"
        assert world.taken == world.assigned == 0

    asyncio.run(check())


def test_demo_telegram_commands_route_through_dispatcher(tmp_path):
    class LocalBot(Bot):
        replies = []

        async def __call__(self, method, request_timeout=None):
            assert isinstance(method, SendMessage)
            self.replies.append(method.text)

    async def check():
        dispatcher = demo_dispatcher(tmp_path, {42})
        async with LocalBot("123456:local-fixture") as bot:
            for index, (user, text) in enumerate(
                [(7, "/fill on"), (42, "/demo fill"), (42, "/fill on"), (42, "/demo fill")], 1,
            ):
                await dispatcher.feed_update(bot, Update.model_validate({
                    "update_id": index,
                    "message": {
                        "message_id": index, "date": 1_800_000_000, "text": text,
                        "chat": {"id": user, "type": "private"},
                        "from": {"id": user, "is_bot": False, "first_name": "Demo"},
                    },
                }))
        assert len(bot.replies) == 4
        assert "Нет доступа" in bot.replies[0]
        assert "нет предложения" in bot.replies[1]
        assert "настройка сохранена" in bot.replies[2]
        assert "confirmed" in bot.replies[3]

    asyncio.run(check())


def test_saved_dispatch_snapshot_can_be_replayed(tmp_path):
    async def check():
        world = DemoWorld(DEMO_DAY, "fill")
        scanner = Scanner(world)
        history = PreviewHistory(tmp_path / "history.sqlite3")
        preview = RebornPreview(history)
        dispatch = DispatchSnapshot(
            DEMO_DAY.date(), {world.driver.driver_id: TimeWindow("08:00", "18:00")},
            await world.assignments(DEMO_DAY.date()), await world.drivers(),
        )
        modes = {("fill", "", ""): True}
        _, inputs = await preview.driver_proposals(scanner, dispatch, 0, modes, DEMO_DAY)
        history.record(DEMO_DAY, [], {
            **inputs, "now": DEMO_DAY.isoformat(), "separate_fill": True, "modes": [["fill", "", "", True]],
        })
        counts = await replay(history.path, 1)
        assert counts["snapshots"] == counts["with_dispatch"] == counts["fill"] == 1

    asyncio.run(check())


def test_snapshot_confirms_full_replacement_once_and_only_for_the_expected_car(tmp_path):
    preview = RebornPreview(PreviewHistory(tmp_path / "history.sqlite3"))
    day = DEMO_DAY.date()
    proposal = DispatchProposal("driver", "car", ("new",), "old")
    snapshot = DispatchSnapshot(day, {}, [], [])
    assert preview.observe_assignments(snapshot) == []
    preview.awaiting_confirmation["driver"] = proposal
    new = Assignment("new", "driver", "DR", True, car_id="wrong-car")
    old = Assignment("old", "", "C", True)
    snapshot.assignments = [new, old]
    assert preview.observe_assignments(snapshot) == []
    new = replace(new, car_id="car")
    snapshot.assignments = [new, replace(old, driver_id="driver", car_id="car", route_status="DR")]
    assert preview.observe_assignments(snapshot) == []
    snapshot.assignments = [new, new, old]
    assert preview.observe_assignments(snapshot) == []
    snapshot.assignments = [new, old]
    assert preview.observe_assignments(snapshot) == [proposal]
    assert preview.observe_assignments(snapshot) == []
