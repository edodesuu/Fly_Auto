"""Изменяемое состояние бота в памяти процесса."""

from dataclasses import dataclass, field

from bot.planner import Plan
from bot.steal import StealWatch
from bot.timefilter import TimeWindow


@dataclass
class DriverWatch:
    """Слежение /driver: план для водителя, который бот пересчитывает каждый скан."""

    chat_id: int
    driver_id: str
    driver_name: str
    window: TimeWindow
    plan: Plan


@dataclass
class BotState:
    paused: set[int] = field(default_factory=set)
    # Окно времени pickup по чатам: применяется к уведомлениям и всем командам.
    windows: dict[int, TimeWindow] = field(default_factory=dict)
    # Слежения /driver по ID водителя ASM.
    watches: dict[str, DriverWatch] = field(default_factory=dict)
    # Чаты, которым слать новые «хорошие» трипы (по умолчанию выключено, /alerts on).
    good_alerts: set[int] = field(default_factory=set)
    # Статус отмены назначений ASM на прошлой проверке (trip_id → отменён); None — ещё не смотрели.
    cancel_snapshot: dict[str, bool] | None = None
    # Окна /steal по чатам: свободные трипы triplink, о которых сообщить, когда их заберут.
    steal_watches: dict[int, StealWatch] = field(default_factory=dict)
    last_error: str | None = None
    # Уже сообщили чатам, что sentry требует captcha (сбрасывается после удачного скана).
    captcha_notified: bool = False

    def reserved_trip_ids(self, except_driver: str | None = None) -> set[int]:
        """Трипы, уже предложенные другим водителям, — чтобы не отдать один трип двоим."""
        return {
            tid for did, w in self.watches.items() if did != except_driver for tid in w.plan.trip_ids
        }
