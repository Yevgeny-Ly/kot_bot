import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogCategory:
    title: str
    folder_paths: tuple[str, ...]
    include_descendants: bool = False


CATEGORIES = {
    "iphone": CatalogCategory(
        "iPhone", ("Смартфоны/Apple",), include_descendants=True
    ),
    "redmi": CatalogCategory(
        "Redmi",
        ("Смартфоны/Xiaomi/Redmi", "Смартфоны/Xiaomi/Redmi Note"),
        include_descendants=True,
    ),
    "xiaomi": CatalogCategory(
        "Xiaomi", ("Смартфоны/Xiaomi",), include_descendants=True
    ),
    "realme": CatalogCategory(
        "Realme", ("Смартфоны/Realme",), include_descendants=True
    ),
    "poco": CatalogCategory(
        "Poco", ("Смартфоны/Poco",), include_descendants=True
    ),
    "infinix": CatalogCategory(
        "Infinix", ("Смартфоны/Infinix",), include_descendants=True
    ),
    "honor": CatalogCategory(
        "Honor", ("Смартфоны/Honor",), include_descendants=True
    ),
    "huawei": CatalogCategory(
        "Huawei", ("Смартфоны/Huawei",), include_descendants=True
    ),
    "samsung": CatalogCategory(
        "Samsung", ("Смартфоны/Samsung",), include_descendants=True
    ),
    "tecno": CatalogCategory(
        "Tecno", ("Смартфоны/Tecno",), include_descendants=True
    ),
    "pad": CatalogCategory("Планшеты", ("Планшеты",), include_descendants=True),
    "music_speaker": CatalogCategory(
        "Колонки", ("Портативные колонки",), include_descendants=True
    ),
    "headphones": CatalogCategory(
        "Наушники", ("Наушники",), include_descendants=True
    ),
    "watches": CatalogCategory("Часы", ("Часы",), include_descendants=True),
    "button_telephones": CatalogCategory(
        "Кнопочные телефоны", ("Кнопки",), include_descendants=True
    ),
    "other": CatalogCategory("Другие товары", ()),
}


def category_for_folder_path(path):
    """Return the configured category or a stable category for a new folder."""
    if not path:
        return "other", None

    matches = []
    for key, category in CATEGORIES.items():
        for target in category.folder_paths:
            if path == target or (
                category.include_descendants and path.startswith(target + "/")
            ):
                matches.append((len(target), key))
    if matches:
        return max(matches)[1], None

    parts = [part for part in path.split("/") if part]
    if not parts:
        return "other", None

    if parts[0] == "Смартфоны" and len(parts) > 1:
        category_path = "/".join(parts[:2])
        title = parts[1]
    else:
        category_path = parts[0]
        title = parts[0]

    key = "folder_" + hashlib.sha1(category_path.casefold().encode()).hexdigest()[:10]
    return key, CatalogCategory(title, (category_path,), include_descendants=True)
