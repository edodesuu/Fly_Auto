"""Показывает покрытие полей в открытой таблице ASM без вывода записей."""

import asyncio
import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.asm_grid import match_driver_picker, read_driver_picker, read_grid
from bot.dispatch import now_ny


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver-picker", action="store_true", help="Проверить открытый список Veh#")
    parser.add_argument("--vehicle", help="Номер машины для точной сверки")
    parser.add_argument("--driver", help="Имя водителя для точной сверки")
    parser.add_argument("--trip-id", help="Номер выбранного в таблице трипа")
    args = parser.parse_args()
    if args.driver_picker:
        if bool(args.vehicle) != bool(args.driver):
            parser.error("--vehicle и --driver задаются вместе")
        try:
            rows = await read_driver_picker(args.trip_id)
        except OSError:
            raise SystemExit("Список недоступен или строку указанного трипа нельзя подтвердить в ASM") from None
        print(f"driver_rows={len(rows)}")
        if args.vehicle:
            match = match_driver_picker(rows, args.vehicle, args.driver)
            print(f"unique_match={match}")
            if not match:
                raise SystemExit(2)
        if not rows:
            raise SystemExit(2)
        return
    rows = await read_grid(now_ny().date())
    print(f"trips={len(rows)}")
    print(f"lpu={sum(row.pickup_deadline is not None for row in rows.values())}")
    print(f"pickup_eta={sum(row.pickup_eta is not None for row in rows.values())}")
    print(f"dropoff_eta={sum(row.dropoff_eta is not None for row in rows.values())}")
    print(f"pu_zone={sum(bool(row.pickup_zone) for row in rows.values())}")
    if not rows:
        raise SystemExit(2)


if __name__ == "__main__":
    asyncio.run(main())
