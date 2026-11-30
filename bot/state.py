"""Изменяемое состояние бота в памяти процесса."""

from dataclasses import dataclass, field

from bot.timefilter import TimeWindow


@dataclass
class BotState:
    paused: set[int] = field(default_factory=set)
    # Окно времени pickup по чатам: применяется к уведомлениям и всем командам.
    windows: dict[int, TimeWindow] = field(default_factory=dict)
    last_error: str | None = None
