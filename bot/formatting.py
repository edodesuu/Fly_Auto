"""Тексты и кнопки сообщений бота (HTML-разметка Telegram)."""

from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.models import Trip, TripGroup
from bot.rules import GROUP_MIN_PER_HOUR, SOLO_MIN_PER_HOUR, group_per_hour, per_hour
from bot.scoring import maps_link
from bot.travel import block_minutes, ride_minutes

MESSAGE_LIMIT = 4000


def trip_line(t: Trip) -> str:
    """Короткая строка трипа: ID, плановые PU–DO, районы, мили, реальные минуты, цена, $/час.

    Минуты и $/час — по модели фактических поездок, а не по плану брокера.
    """
    times = t.pickup_at[11:16] + (f"–{t.dropoff_at[11:16]}" if t.dropoff_at else "")
    hourly = per_hour(t)
    mark = "✅" if hourly >= SOLO_MIN_PER_HOUR else "⚠️"
    return (
        f'<a href="{maps_link(t.pickup, t.dropoff)}">{escape(t.trip_id)}</a> '
        f"<b>{times}</b> {escape(t.pickup_county)} → {escape(t.dropoff_county)} · "
        f"{t.mileage:.1f} mi · ~{round(ride_minutes(t))} мин · 👥{t.passengers}{_wheelchair(t)} · "
        f"<b>${t.pay:.2f}</b> · {mark}${hourly:.0f}/ч"
    )


def _wheelchair(t: Trip) -> str:
    return f" · ♿ <b>{escape(t.service_level)}</b>" if t.wheelchair else ""


def trip_card(t: Trip) -> str:
    """Подробная карточка трипа с адресами."""
    return (
        f"{trip_line(t)}\n"
        f"   📍 {escape(t.pickup_address)}\n"
        f"   🏁 {escape(t.dropoff_address)}\n"
        f"   🧾 {escape(t.service_level)}"
    )


GROUP_NAMES = {2: "ДАБЛ", 3: "ТРИПЛ"}


def group_title(g: TripGroup) -> str:
    return GROUP_NAMES.get(len(g.trips), f"МУЛЬТИ ×{len(g.trips)}")


def group_text(g: TripGroup) -> str:
    """Карточка группы: сумма, разброс pickup/drop-off, все трипы с адресами."""
    cards = "\n\n".join(trip_card(t) for t in g.trips)
    hourly = group_per_hour(g)
    mark = "✅" if hourly >= GROUP_MIN_PER_HOUR else "⚠️"
    return (
        f"🔗 <b>{group_title(g)} ${g.total_pay:.2f}</b> · 👥 {g.passengers} · "
        f"весь блок ~{round(block_minutes(g.trips))} мин · {mark}<b>${hourly:.0f}/ч</b>\n"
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
