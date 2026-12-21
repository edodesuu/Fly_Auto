import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta

from bot.asm_grid import GridTiming, match_driver_picker, parse_grid
from bot.asm import Assignment
from bot.demo import BROOKLYN, DEMO_DAY, DemoWorld
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchSnapshot, RebornPreview
from bot.scanner import Scanner
from bot.timefilter import TimeWindow


def test_grid_ignores_other_days_and_conflicting_trip_rows():
    day = date(2026, 12, 21)
    rows = [
        {"trip_id": "T1", "LPU": "07:35", "AA Est. PU Time": "12/21/2026 07:23",
         "AA Est. DO Time": "12/21/2026 8:00 AM", "Veh#": " LF-1 ", "PU Zone": " Zone A "},
        {"trip_id": "T2", "LPU": "08:10", "AA Est. DO Time": "12/20/2026 08:45"},
        {"trip_id": "T3", "LPU": "08:10"},
        {"trip_id": "T3", "LPU": "09:10"},
    ]
    timings = parse_grid(rows, day)
    assert timings["T1"] == GridTiming(datetime(2026, 12, 21, 7, 35), datetime(2026, 12, 21, 8),
                                       "zone a", "lf-1", datetime(2026, 12, 21, 7, 23))
    assert timings["T2"].dropoff_eta is None
    assert "T3" not in timings


def test_picker_checks_both_vehicle_and_driver_and_rejects_duplicates():
    row = {"Car #": "LF-0013", "Driver Name": "ДЕМО, ВОДИТЕЛЬ"}
    assert match_driver_picker([row], "lf-0013", "Демо Водитель")
    assert not match_driver_picker([row], "LF-0014", "Демо Водитель")
    assert not match_driver_picker([row], "LF-0013", "Другой Водитель")
    assert not match_driver_picker([row, row], "LF-0013", "Демо Водитель")


def test_confirmed_trip_uses_grid_lpu_and_blacklist(tmp_path):
    async def check():
        world = DemoWorld(DEMO_DAY, "fill")
        scanner = Scanner(world)
        preview = RebornPreview(PreviewHistory(tmp_path / "history.sqlite3"))
        dispatch = DispatchSnapshot(
            DEMO_DAY.date(), {world.driver.driver_id: TimeWindow("08:00", "18:00")},
            await world.assignments(DEMO_DAY.date()), await world.drivers(),
        )
        assert world.driver.point == BROOKLYN
        modes = {("fill", "", ""): True}
        now = DEMO_DAY + timedelta(minutes=22)
        await preview.driver_proposals(scanner, dispatch, 0, modes, now)
        assert not preview.dispatch_proposals
        dispatch.grid["DEMO-1"] = GridTiming(
            pickup_deadline=now + timedelta(minutes=5), pickup_zone="zone a",
        )
        await preview.driver_proposals(scanner, dispatch, 0, modes, now)
        assert preview.dispatch_proposals[world.driver.driver_id].trips == ("DEMO-1",)
        modes["blacklist", world.driver.driver_id, "ZONE A"] = True
        await preview.driver_proposals(scanner, dispatch, 0, modes, now)
        assert not preview.dispatch_proposals

    asyncio.run(check())


def test_live_dropoff_eta_applies_only_to_the_assigned_vehicle(tmp_path):
    async def check():
        world = DemoWorld(DEMO_DAY, "fix")
        assigned = world.routes["DEMO-1"]
        world.routes["DEMO-1"] = Assignment(
            assigned.trip_id, world.driver.driver_id, "OR", True, car_id=world.driver.car_id,
        )
        world.owned["DEMO-1"] = replace(world.owned["DEMO-1"], pickup=BROOKLYN, dropoff=BROOKLYN)
        world.market["DEMO-2"] = replace(
            world.market["DEMO-2"], pickup_at=(DEMO_DAY + timedelta(minutes=50)).isoformat(" "),
        )
        scanner = Scanner(world)
        scanner.upcoming = list(world.market.values())
        preview = RebornPreview(PreviewHistory(tmp_path / "history.sqlite3"))
        dispatch = DispatchSnapshot(
            DEMO_DAY.date(), {world.driver.driver_id: TimeWindow("08:00", "18:00")},
            await world.assignments(DEMO_DAY.date()), await world.drivers(),
            {"DEMO-1": GridTiming(dropoff_eta=DEMO_DAY + timedelta(hours=1), vehicle="other")},
        )
        modes = {("fill", "", ""): True}
        await preview.driver_proposals(scanner, dispatch, 0, modes, DEMO_DAY)
        assert preview.dispatch_proposals[world.driver.driver_id].trips == ("DEMO-2",)
        dispatch.grid["DEMO-1"] = replace(dispatch.grid["DEMO-1"], vehicle=world.driver.vehicle.casefold())
        await preview.driver_proposals(scanner, dispatch, 0, modes, DEMO_DAY)
        assert not preview.dispatch_proposals

    asyncio.run(check())
