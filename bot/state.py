"""Изменяемое состояние бота в памяти процесса."""

from dataclasses import dataclass, field


@dataclass
class BotState:
    paused: set[int] = field(default_factory=set)
    last_error: str | None = None
