"""Окно времени pickup: «8-12», «08:30-11», «22-02» (через полночь)."""

import re
from dataclasses import dataclass

from bot.models import Trip

_TIME = r"(\d{1,2})(?::(\d{2}))?"
_WINDOW_RE = re.compile(rf"^{_TIME}\s*[-–]\s*{_TIME}$")


@dataclass(frozen=True)
class TimeWindow:
    start: str  # "HH:MM"
    end: str

    def contains(self, t: Trip) -> bool:
        hhmm = t.pickup_at[11:16]
        if self.start <= self.end:
            return self.start <= hhmm <= self.end
        return hhmm >= self.start or hhmm <= self.end

    def __str__(self) -> str:
        return f"{self.start}–{self.end}"


def _hhmm(h: str, m: str | None) -> str | None:
    hour, minute = int(h), int(m or 0)
    if hour > 24 or minute > 59 or (hour == 24 and minute):
        return None
    return "23:59" if hour == 24 else f"{hour:02d}:{minute:02d}"


def parse_window(text: str) -> TimeWindow | None:
    """«8-12» → 08:00–12:00; None, если это не окно времени."""
    m = _WINDOW_RE.match(text.strip())
    if not m:
        return None
    start, end = _hhmm(m[1], m[2]), _hhmm(m[3], m[4])
    return TimeWindow(start, end) if start and end else None


def split_window(args: str | None) -> tuple[TimeWindow | None, str]:
    """Выделяет из аргументов команды окно времени, остальное возвращает как есть."""
    rest: list[str] = []
    window = None
    for word in (args or "").split():
        found = parse_window(word)
        if found and window is None:
            window = found
        else:
            rest.append(word)
    return window, " ".join(rest)


def in_window(t: Trip, window: TimeWindow | None) -> bool:
    return window is None or window.contains(t)


def by_time(trips: list[Trip]) -> list[Trip]:
    """Сортировка по времени pickup — единый порядок вывода во всех списках."""
    return sorted(trips, key=lambda t: t.pickup_at)
