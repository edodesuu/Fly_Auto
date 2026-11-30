"""Тексты и кнопки сообщений бота (HTML-разметка Telegram)."""

from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.models import Trip, TripGroup
from bot.scoring import maps_link

MESSAGE_LIMIT = 4000


def trip_line(t: Trip) -> str:
    """Короткая строка трипа: ID со ссылкой на маршрут, время PU–DO, районы, мили, минуты, цена."""
    times = t.pickup_at[11:16] + (f"–{t.dropoff_at[11:16]}" if t.dropoff_at else "")
    minutes = t.duration_minutes
    per_hour = t.pay_per_hour
    return (
        f'<a href="{maps_link(t.pickup, t.dropoff)}">{escape(t.trip_id)}</a> '
        f"<b>{times}</b> {escape(t.pickup_county)} → {escape(t.dropoff_county)} · "
        f"{t.mileage:.1f} mi" + (f" · {round(minutes)} мин" if minutes else "") +
        f" · <b>${t.pay:.2f}</b>" + (f" · ${per_hour:.0f}/ч" if per_hour else "")
    )


def trip_card(t: Trip) -> str:
    """Подробная карточка трипа с адресами."""
    return (
        f"{trip_line(t)}\n"
        f"   📍 {escape(t.pickup_address)}\n"
        f"   🏁 {escape(t.dropoff_address)}\n"
        f"   👥 {t.passengers} · {escape(t.service_level)}"
    )


GROUP_NAMES = {2: "ДАБЛ", 3: "ТРИПЛ"}


def group_title(g: TripGroup) -> str:
    return GROUP_NAMES.get(len(g.trips), f"МУЛЬТИ ×{len(g.trips)}")


def group_text(g: TripGroup) -> str:
    """Карточка группы: сумма, разброс pickup/drop-off, все трипы с адресами."""
    cards = "\n\n".join(trip_card(t) for t in g.trips)
    return (
        f"🔗 <b>{group_title(g)} ${g.total_pay:.2f}</b> · 👥 {g.passengers}\n"
        f"pickup-ы в пределах {g.pickup_spread_miles:.1f} mi и {round(g.span_minutes)} мин, "
        f"drop-off-ы в пределах {g.dropoff_spread_miles:.1f} mi\n\n{cards}"
    )


def group_keyboard(g: TripGroup) -> InlineKeyboardMarkup:
    """Кнопка общего маршрута: все pickup-ы по времени, затем все drop-off-ы."""
    route = maps_link(*(t.pickup for t in g.trips), *(t.dropoff for t in g.trips))
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗺 Общий маршрут", url=route)]])


def chunk_lines(header: str, lines: list[str]) -> list[str]:
    """Режет список строк на сообщения не длиннее лимита Telegram."""
    chunks: list[str] = []
    current = header
    for line in lines:
        if len(current) + len(line) + 1 > MESSAGE_LIMIT:
            chunks.append(current)
            current = ""
        current += ("\n" if current else "") + line
    if current:
        chunks.append(current)
    return chunks
