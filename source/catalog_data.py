from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogCategory:
    title: str
    folder_paths: tuple[str, ...]
    include_descendants: bool = False


CATEGORIES = {
    "iphone": CatalogCategory("iPhone", ("Смартфоны/Apple",)),
    "xiaomi": CatalogCategory("Xiaomi", ("Смартфоны/Xiaomi",)),
    "realme": CatalogCategory("Realme", ("Смартфоны/Realme",)),
    "poco": CatalogCategory("Poco", ("Смартфоны/Poco",)),
    "redmi": CatalogCategory(
        "Redmi", ("Смартфоны/Xiaomi/Redmi",), include_descendants=True
    ),
    "infinix": CatalogCategory("Infinix", ("Смартфоны/Infinix",)),
    "pad": CatalogCategory("Планшеты", ("Планшеты",), include_descendants=True),
    "music_speaker": CatalogCategory(
        "Колонки", ("Портативные колонки",), include_descendants=True
    ),
    "button_telephones": CatalogCategory("Кнопочные телефоны", ("Кнопки",)),
}
