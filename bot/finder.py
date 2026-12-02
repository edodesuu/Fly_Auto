"""/find: что водитель может взять прямо сейчас, оттуда, где он есть.

Точка и момент старта — локация машины «сейчас» или, если водитель на трипе (OR/PU), DO этого
трипа в момент его окончания. Кандидаты — блоки биржи (одиночные и группы) с первым pickup
в ближайшие FIND_HORIZON_MINUTES от момента старта, до которых водитель успевает доехать и после
которых успевает к следующему назначенному трипу. Ранжирование — по $ за минуту занятости.
"""

from datetime import timedelta

from bot.planner import LATE_SLACK_MINUTES, Leg, Stop, build_blocks, reach
from bot.models import Trip

FIND_HORIZON_MINUTES = 60
FIND_LIMIT = 5


def find_now(
    origin: Stop,
    until: Stop | None,
    market: list[Trip],
    reserved: set[int],
    horizon: float = FIND_HORIZON_MINUTES,
    limit: int = FIND_LIMIT,
) -> list[Leg]:
    """Лучшие непересекающиеся варианты «взять сейчас» из origin, по $/мин занятости."""
    lo = (origin.at - timedelta(minutes=LATE_SLACK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    hi = (origin.at + timedelta(minutes=horizon)).strftime("%Y-%m-%d %H:%M:%S")
    pool = [t for t in market if t.id not in reserved and lo <= t.pickup_at <= hi]
    legs = [leg for b in build_blocks(pool) if (leg := reach(origin.point, origin.at, b, until))]
    legs.sort(key=lambda leg: leg.per_minute, reverse=True)
    chosen: list[Leg] = []
    used: set[int] = set()
    for leg in legs:
        ids = {t.id for t in leg.block.trips}
        if ids & used:
            continue
        chosen.append(leg)
        used |= ids
        if len(chosen) >= limit:
            break
    return chosen
