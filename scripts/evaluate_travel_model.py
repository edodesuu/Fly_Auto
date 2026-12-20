"""Проверка ETA на поздней части архива. Печатает только агрегаты."""

import argparse
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import mean, median, quantiles
import sys

from build_travel_model import RAW, ROOT, build_model, load, mark_shared, solo_trips

sys.path.insert(0, str(ROOT))

from bot import travel
from bot.models import Point, Trip


def timestamp(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def summary(label: str, errors: list[float]) -> None:
    if not errors:
        print(f"{label}: no qualifying examples")
        return
    absolute = [abs(value) for value in errors]
    p90 = quantiles(absolute, n=10, method="inclusive")[8] if len(absolute) > 1 else absolute[0]
    print(f"{label}: n={len(errors)}, MAE={mean(absolute):.2f}, "
          f"median abs={median(absolute):.2f}, p90 abs={p90:.2f}, "
          f"bias (estimate - actual)={mean(errors):+.2f}, "
          f"under by >5 min={sum(value < -5 for value in errors) / len(errors):.1%}")


def point(coords: dict) -> Point:
    return Point(coords["lat"], coords["lng"])


def evaluate(rows: list[dict], cutoff: date) -> None:
    train = [row for row in rows if row["do"].date() < cutoff]
    holdout = [row for row in rows if row["pu"].date() >= cutoff]
    if not solo_trips(train) or not solo_trips(holdout):
        raise ValueError("Need qualifying solo trips on both sides of the cutoff.")
    print(f"Train through {max(row['do'].date() for row in train)}, "
          f"holdout {cutoff} through {max(row['pu'].date() for row in holdout)}")
    print(f"Completed trips: train={len(train)}, holdout={len(holdout)}")
    model = build_model(train, "train")
    travel.set_model(model)
    model_errors = []
    broker_errors = []
    for row in solo_trips(holdout):
        pickup = timestamp(row["scheduled_pu"])
        dropoff = timestamp(row["scheduled_do"])
        if not pickup or not dropoff:
            continue
        planned = (dropoff - pickup).total_seconds() / 60
        if not 0 < planned < 240:
            continue
        trip = Trip(0, "", pickup.isoformat(), row["pc"], row["dc"], "", "",
                    None, None, row["miles"], 0, 1, "")
        model_errors.append(travel.ride_minutes(trip) - row["minutes"])
        broker_errors.append(planned - row["minutes"])
    summary("Broker scheduled PU->DO", broker_errors)
    summary("Archive ETA PU->DO", model_errors)

    by_driver = defaultdict(list)
    for row in holdout:
        if row["driver"]:
            by_driver[(row["driver"], row["pu"].date())].append(row)
    gaps = []
    for trips in by_driver.values():
        trips.sort(key=lambda row: row["pu"])
        for previous, following in zip(trips, trips[1:]):
            arrival = following["arrival"]
            if previous["shared"] or following["shared"] or arrival is None:
                continue
            gap = (arrival - previous["do"]).total_seconds() / 60
            if 0 < gap <= 90:
                estimate = travel.drive_minutes(point(previous["q"]), point(following["p"]), previous["do"])
                gaps.append(estimate - gap)
    summary("Deadhead ETA vs elapsed DO->next arrival (includes possible idle time)", gaps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--cutoff", type=date.fromisoformat, default=date(2026, 4, 1))
    args = parser.parse_args()
    rows = load(args.raw)
    mark_shared(rows)
    evaluate(rows, args.cutoff)


if __name__ == "__main__":
    main()
