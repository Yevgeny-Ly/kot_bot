from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from catalog_data import CATEGORIES
from services.pricing import format_price


_CATEGORY_BRAND_PREFIXES = {
    "iphone": ("Apple ",),
    "redmi": ("Xiaomi Redmi ", "Redmi ", "Xiaomi "),
    "xiaomi": ("Xiaomi ",),
    "realme": ("Realme ",),
    "poco": ("POCO ", "Poco "),
    "infinix": ("Infinix ",),
    "honor": ("Honor ",),
    "huawei": ("Huawei ",),
    "samsung": ("Samsung Galaxy ", "Samsung "),
    "tecno": ("Tecno ",),
    "music_speaker": ("Яндекс Станция ",),
}


def display_product_name(category_key, product_name):
    name = product_name.strip()
    for prefix in _CATEGORY_BRAND_PREFIXES.get(category_key, ()):
        if name.casefold().startswith(prefix.casefold()):
            return name[len(prefix) :].strip()
    return name


def generation_catalog_keyboard(category_keys):
    rows = [
        [
            InlineKeyboardButton(
                text=CATEGORIES[key].title,
                callback_data=f"category:{key}",
            )
        ]
        for key in category_keys
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def generation_products_keyboard(
    category_key, page, total, page_size, products
):
    rows = []
    for product in products:
        sku = product.get("sku")
        if not sku:
            continue
        price = format_price(product["price"])
        suffix = f" — {price}"
        name = display_product_name(category_key, product["name"])
        max_name_length = max(1, 64 - len(suffix))
        if len(name) > max_name_length:
            name = name[: max_name_length - 1].rstrip() + "…"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{name}{suffix}",
                    callback_data=f"catalog:product:{category_key}:{page}:{sku}",
                )
            ]
        )

    last_page = max((total - 1) // page_size, 0)
    navigation = []

    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="Предыдущая страница",
                callback_data=f"products:{category_key}:{page - 1}",
            )
        )
    if page < last_page:
        navigation.append(
            InlineKeyboardButton(
                text="Следующая страница",
                callback_data=f"products:{category_key}:{page + 1}",
            )
        )

    if navigation:
        rows.append(navigation)
    rows.append(
        [InlineKeyboardButton(text="⬅ Назад", callback_data="catalog")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def generation_product_detail_keyboard(category_key, page, sku):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="−",
                    callback_data=f"catalog:quantity:decrease:{category_key}:{page}:{sku}",
                ),
                InlineKeyboardButton(
                    text="+",
                    callback_data=f"catalog:quantity:increase:{category_key}:{page}:{sku}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅ К списку товаров",
                    callback_data=f"products:{category_key}:{page}",
                )
            ],
        ]
    )
