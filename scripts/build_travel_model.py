"""Строит bot/travel_model.json — модель фактического времени в пути по архиву трипов компании.

Источник — сырые выгрузки sentry в data/company_archive/raw/*.json (там есть фактические
pick_up_timestamp / drop_off_timestamp и координаты). В модель попадают только агрегаты
(медианы по часу и дистанции), никаких данных пациентов.

Запуск: .venv/Scripts/python scripts/build_travel_model.py [папка raw]
"""

import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "company_archive" / "raw"
OUT = ROOT / "bot" / "travel_model.json"

# Края корзин дистанции, мили. Время внутри корзины интерполируется по медианам соседних.
MILE_EDGES = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40]
MIN_SAMPLES = 40
MIN_COUNTY_SAMPLES = 300
EARTH_RADIUS_MILES = 3958.8


def _haversine(a: dict, b: dict) -> float:
    d_lat = math.radians(b["lat"] - a["lat"])
    d_lng = math.radians(b["lng"] - a["lng"])
    h = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(a["lat"])) * math.cos(math.radians(b["lat"])) * math.sin(d_lng / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


def _bucket(miles: float) -> int | None:
    for i in range(len(MILE_EDGES) - 1):
        if MILE_EDGES[i] <= miles < MILE_EDGES[i + 1]:
            return i
    return None


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def load(raw: Path) -> list[dict]:
    rows = []
    for f in sorted(raw.glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8")).get("rows", []):
            leg = r.get("leg") or {}
            try:
                pick, drop = leg["pick_up"]["location"], leg["drop_off"]["location"]
                p, q = pick["coordinates"], drop["coordinates"]
                pu, do = _ts(r["pick_up_timestamp"]), _ts(r["drop_off_timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (pu and do and p and q):
                continue
            minutes = (do - pu).total_seconds() / 60
            miles = float(leg.get("mileage") or 0)
            if miles <= 0 or not 0 < minutes < 240:
                continue
            arrival = _ts(r.get("pick_up_arrival_timestamp"))
            rows.append({
                "driver": (r.get("driver") or {}).get("id"),
                "pu": pu, "do": do, "arrival": arrival,
                "scheduled_pu": r.get("scheduled_pick_up_timestamp"),
                "scheduled_do": r.get("scheduled_drop_off_timestamp"),
                "minutes": minutes, "miles": miles, "straight": _haversine(p, q),
                "p": p, "q": q,
                "pc": (pick.get("county") or {}).get("name", "?"),
                "dc": (drop.get("county") or {}).get("name", "?"),
            })
    return rows


def mark_shared(rows: list[dict]) -> None:
    """Трип, пересекающийся по времени с другим трипом того же водителя, — часть группы (дабла)."""
    by_driver = defaultdict(list)
    for r in rows:
        r["shared"] = False
        if r["driver"]:
            by_driver[(r["driver"], r["pu"].date())].append(r)
    for trips in by_driver.values():
        trips.sort(key=lambda r: r["pu"])
        for a, b in zip(trips, trips[1:]):
            if b["pu"] < a["do"]:
                a["shared"] = b["shared"] = True


def table(rows: list[dict], dist_key: str) -> dict[str, list[float | None]]:
    """Медиана минут: час → по корзинам дистанции (None, если мало данных)."""
    cells = defaultdict(list)
    for r in rows:
        b = _bucket(r[dist_key])
        if b is not None:
            cells[(r["pu"].hour, b)].append(r["minutes"])
    result = {}
    for hour in range(24):
        row = []
        for b in range(len(MILE_EDGES) - 1):
            v = cells.get((hour, b), [])
            row.append(round(statistics.median(v), 1) if len(v) >= MIN_SAMPLES else None)
        result[str(hour)] = row
    return result


def bucket_centers(rows: list[dict], dist_key: str) -> list[float]:
    """Медиана дистанции в каждой корзине — точка, к которой привязана медиана времени."""
    cells = defaultdict(list)
    for r in rows:
        b = _bucket(r[dist_key])
        if b is not None:
            cells[b].append(r[dist_key])
    return [
        round(statistics.median(cells[b]), 2) if cells[b] else (MILE_EDGES[b] + MILE_EDGES[b + 1]) / 2
        for b in range(len(MILE_EDGES) - 1)
    ]


def solo_trips(rows: list[dict]) -> list[dict]:
    # Отсекаем явный мусор отметок: быстрее 1.2 мин/миля (50 mph) или медленнее 20 мин/миля.
    return [r for r in rows if not r["shared"] and 1.2 < r["minutes"] / r["miles"] < 20]


def build_model(rows: list[dict], source: str) -> dict:
    import bot.travel as travel

    solo = solo_trips(rows)
    road = table(solo, "miles")
    straight = table(solo, "straight")

    model = {
        "source": f"{source}: {len(rows)} выполненных трипов, {len(solo)} одиночных",
        "mile_edges": MILE_EDGES,
        "road_centers": bucket_centers(solo, "miles"),
        "straight_centers": bucket_centers(solo, "straight"),
        "road": road,
        "straight": straight,
    }
    # Поправка на пару районов: во сколько раз медленнее/быстрее типичного при том же часе и дистанции.
    travel.set_model(model)
    ratios = defaultdict(list)
    for r in solo:
        ratios[f'{r["pc"]}|{r["dc"]}'].append(r["minutes"] / travel.ride_minutes_by_road(r["miles"], r["pu"].hour))
    model["county_factor"] = {
        k: round(statistics.median(v), 3) for k, v in sorted(ratios.items()) if len(v) >= MIN_COUNTY_SAMPLES
    }
    waits = [
        (r["pu"] - r["arrival"]).total_seconds() / 60
        for r in rows if r["arrival"] and 0 <= (r["pu"] - r["arrival"]).total_seconds() / 60 < 60
    ]
    model["pickup_wait_minutes"] = round(statistics.median(waits), 1) if waits else 5.0
    return model


def main() -> None:
    raw = Path(sys.argv[1]) if len(sys.argv) > 1 else RAW
    rows = load(raw)
    mark_shared(rows)
    model = build_model(rows, raw.name)
    OUT.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    print(model["source"], "->", OUT)
    print("ожидание на pickup, медиана:", model["pickup_wait_minutes"], "мин")
    print("поправки районов:", model["county_factor"])


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
