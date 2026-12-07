"""/steal: свободные трипы triplink в ближайший час и слежение, какие из них уже забрали."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import escape

from bot.triplink import STATUS_AVAILABLE, TriplinkTrip

WINDOW = timedelta(hours=1)
STAMP = "%Y-%m-%d %H:%M:%S"


@dataclass
class StealWatch:
    """Окно /steal чата: трипы, которые были свободны, — чтобы сообщить, когда их заберут."""

    chat_id: int
    start: str  # "YYYY-MM-DD HH:MM:SS", NY
    end: str
    trips: dict[str, TriplinkTrip] = field(default_factory=dict)

    @property
    def date(self) -> str:
        return self.start[:10]


def steal_window(now: datetime, start_hhmm: str | None) -> tuple[str, str]:
    """Окно на час: от «сейчас» или от заданного HH:MM сегодня; не переходит через полночь."""
    start = now
    if start_hhmm:
        hour, minute = (int(x) for x in start_hhmm.split(":"))
        start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    end = min(start + WINDOW, start.replace(hour=23, minute=59, second=59, microsecond=0))
    return start.strftime(STAMP), end.strftime(STAMP)


def available_in(trips: list[TriplinkTrip], start: str, end: str) -> list[TriplinkTrip]:
    """Свободные трипы с pickup в окне, по времени pickup."""
    found = [t for t in trips if t.status == STATUS_AVAILABLE and start <= t.pu_time <= end]
    return sorted(found, key=lambda t: t.pu_time)


def taken(watch: StealWatch, current: list[TriplinkTrip]) -> list[TriplinkTrip]:
    """Трипы окна, которых больше нет среди свободных; убирает их из слежения."""
    free = {t.trip_id for t in current if t.status == STATUS_AVAILABLE}
    gone = [t for tid, t in watch.trips.items() if tid not in free]
    for t in gone:
        del watch.trips[t.trip_id]
    return gone


def trip_card(t: TriplinkTrip) -> str:
    """Карточка трипа: PU/DO время и адрес, мили, пассажир, телефон."""
    miles = f"{t.miles:.1f} mi" if t.miles is not None else "? mi"
    rate = f" · ${escape(t.rate)}" if t.rate else ""
    return (
        f"🆔 <code>{escape(t.trip_id)}</code> · {miles}{rate}\n"
        f"🟢 PU {t.pu_time[11:16]} — {escape(t.pu_address)}\n"
        f"🔴 DO {t.do_time[11:16]} — {escape(t.do_address)}\n"
        f"👤 {escape(t.pax_name) or '—'} · 📞 {escape(t.phone) or '—'}"
    )
