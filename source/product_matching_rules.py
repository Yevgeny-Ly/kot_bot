"""Правила нормализации названий для сопоставления прайсов."""

import re
import unicodedata


SPELLING_RULES = (
    (r"\bredme\b", "redmi"),
    (r"\bgrey\b", "gray"),
    (r"\blavander\b", "lavender"),
    (r"\bpoco\s*([a-z]\d+)\s*pro\b", r"poco \1 pro"),
)
COLOR_EMOJI = {
    "🟣": "фиолетовая", "⚫": "серая", "🔵": "синяя",
    "🟢": "зеленая", "🟠": "оранжевая", "⚪": "белая",
    "🔴": "красная",
}
DEFAULT_MARKETS = {"yandex_station": "rst", "tecno": "rst"}
ALTERNATE_COLOR_MODELS = ("samsung_a",)
COLOR_WORDS = frozenset(
    "black white green blue gray silver purple violet gold orange pink "
    "graphite lilac charcoal lavender yellow черный белый зеленый синий серый "
    "серебряный оранжевый фиолетовая зеленая синяя серая черная белая".split()
)
LOOKALIKE = str.maketrans("аеорсхукмтнв", "aeopcxykmthb")
COLOR_ALIASES = {
    "бежевый": "бежевая", "бежевая": "бежевая",
    "изумрудный": "зеленая", "изумрудная": "зеленая",
    "серый": "серая", "черный": "черная", "красный": "красная",
    "black": "черная", "черный": "черная", "gray": "серая", "серый": "серая",
    "blue": "синяя", "синий": "синяя", "green": "зеленая", "зеленый": "зеленая",
    "purple": "фиолетовая", "violet": "фиолетовая", "orange": "оранжевая",
    "оранжевый": "оранжевая", "white": "белая", "silver": "серебряная",
}


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    value = re.sub(r"\(\s*(?:silm|slim)\s+box\s*\)", " ", value)
    value = re.sub(r"\b(?:рст|ростест|eu|global)\b", " ", value)
    for emoji, color in COLOR_EMOJI.items():
        value = value.replace(emoji + "\ufe0f", " " + color + " ").replace(emoji, " " + color + " ")
    value = value.translate(LOOKALIKE)
    value = re.sub(r"\b(s\d{2})\s*\+", r"\1 plus", value)
    value = re.sub(r"(?<=\d)\s*(?:gb|гб)?\s*[/+\\.x×]\s*(?=\d)", " ", value)
    value = re.sub(r"(?<=\d)\s*(?:gb|гб)\b|\b(?:gb|гб)\b", " ", value)
    value = re.sub(r"(?<=\d)\s*(?:mm|мм)\b", "", value)
    for pattern, replacement in SPELLING_RULES:
        value = re.sub(pattern, replacement, value)
    value = re.sub(r"\b([a-z]\d+)pro\b", r"\1 pro", value)
    return " ".join(re.findall(r"[a-zа-я0-9]+", value))


def default_market(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).casefold().replace("ё", "е")
    if "tecno" in normalized:
        return DEFAULT_MARKETS["tecno"]
    if ("yandex" in normalized or "яндекс" in normalized or "станция" in normalized
            or re.match(r"^(?:лайт\s*2|миди|стрит|мини\s*3|дуо\s+макс)\b", normalized)):
        return DEFAULT_MARKETS["yandex_station"]
    return "unknown"


def allows_alternate_color(name: str) -> bool:
    return bool(
        "samsung_a" in ALTERNATE_COLOR_MODELS
        and re.search(r"\b(?:samsung\s+)?a\d{2}s?\b", normalize_name(name))
    )


def alternate_color_key(name: str) -> tuple[str, ...]:
    colors = {normalize_name(word) for word in COLOR_WORDS}
    return tuple(sorted(word for word in normalize_name(name).split()
                        if word not in colors and word not in {"samsung", "galaxy"}))


def matching_key(name: str) -> tuple[str, ...]:
    # Keep model, memory, color and additional features distinct.
    station = bool(re.search(r"яндекс|станция|лайт|миди|стрит|мини\s*3|дуо\s+макс", name.casefold()))
    if station:
        value = unicodedata.normalize("NFKC", name).casefold().replace("ё", "е")
        for emoji, color in COLOR_EMOJI.items():
            value = value.replace(emoji + "\ufe0f", " " + color + " ").replace(emoji, " " + color + " ")
        value = re.sub(r"[a-zа-я]+", lambda m: m.group().translate(LOOKALIKE), value)
        # Normalize the station family and its color in Cyrillic before transliteration.
        original = unicodedata.normalize("NFKC", name).casefold().replace("ё", "е")
        original = re.sub(r"c(?=танц|ин)", "с", original)
        for emoji, color in COLOR_EMOJI.items():
            original = original.replace(emoji + "\ufe0f", " " + color + " ").replace(emoji, " " + color + " ")
        original = re.sub(r"\b(?:яндекс|станция|yandex|station)\b", " ", original)
        original = re.sub(r"\b(?:24вт|с алисой)\b", " ", original)
        words = re.findall(r"[a-zа-я0-9]+", original)
        return tuple(sorted(COLOR_ALIASES.get(w, w) for w in words))
    words = normalize_name(name).split()
    words = [w for w in words if w not in {"samsung", "galaxy"}]
    return tuple(sorted(words))


def expand_station_colors(name: str) -> list[str]:
    if not re.search(r"яндекс|станция|лайт|миди|стрит|мини\s*3|дуо\s+макс", name.casefold()):
        return [name]
    if re.fullmatch(r"\s*дуо\s+макс\s*-?\s*[⚫🟠\ufe0f\s]+", name.casefold()):
        # Egor uses orange for the beige Duo Max and black for black.
        return [f"Дуо Макс {color}" for emoji, color in
                (("⚫", "черная"), ("🟠", "бежевая")) if emoji in name]
    colors = [emoji for emoji in COLOR_EMOJI if emoji in name]
    if len(colors) < 2:
        return [name]
    base = name
    for emoji in colors:
        base = base.replace(emoji + "\ufe0f", "").replace(emoji, "")
    return [f"{base.strip()} {COLOR_EMOJI[emoji]}" for emoji in colors]


def alternate_match(left: str, right: str) -> bool:
    return allows_alternate_color(left) and allows_alternate_color(right) and (
        alternate_color_key(left) == alternate_color_key(right)
    )
