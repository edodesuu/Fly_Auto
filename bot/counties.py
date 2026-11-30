"""Районы Нью-Йорка (county в sentry) и их сокращения для фильтров."""

ALIASES: dict[str, str] = {
    "kings": "Kings", "k": "Kings", "bk": "Kings", "brooklyn": "Kings",
    "queens": "Queens", "q": "Queens", "qn": "Queens",
    "newyork": "New York", "ny": "New York", "mn": "New York", "m": "New York", "manhattan": "New York",
    "bronx": "Bronx", "bx": "Bronx", "b": "Bronx",
    "richmond": "Richmond", "si": "Richmond", "staten": "Richmond", "r": "Richmond",
}
ANY = "*"


def parse_county(word: str) -> str | None:
    """Название county по сокращению; None — неизвестно; ANY — любой район."""
    key = word.strip().lower().replace(" ", "")
    if key in ("*", "any", "все", "любой"):
        return ANY
    return ALIASES.get(key)


def parse_route(args: str | None) -> tuple[str, str] | None:
    """Разбирает «откуда куда»: «bk qn», «kings>queens», «new york - bronx», «* bx».

    Без аргументов — любой маршрут. None — не смогли разобрать.
    """
    if not args or not args.strip():
        return ANY, ANY
    text = args.replace("→", " ").replace(">", " ").replace(" - ", " ")
    text = text.lower().replace("new york", "newyork").replace("staten island", "staten")
    words = text.split()
    if len(words) == 1:
        words.append(ANY)
    if len(words) != 2:
        return None
    pick, drop = parse_county(words[0]), parse_county(words[1])
    if pick is None or drop is None:
        return None
    return pick, drop


def matches(county: str, wanted: str) -> bool:
    return wanted == ANY or county == wanted
