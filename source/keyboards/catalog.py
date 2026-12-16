from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from catalog_data import CATEGORIES
from services.pricing import format_price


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
    category_key, page, total, page_size, products, cart_quantities=None
):
    cart_quantities = cart_quantities or {}
    rows = []
    for product in products:
        sku = product.get("sku")
        if not sku:
            continue
        quantity = cart_quantities.get(sku, 0)
        name = product["name"]
        price = product["price"]
        quantity_label = f"{quantity} шт." if quantity else "0 шт."
        middle_label = f"{name} · {format_price(price)} · {quantity_label}"
        if len(middle_label) > 64:
            suffix = f" · {quantity_label}"
            middle_label = name[: 64 - len(suffix) - 1] + "…" + suffix
        rows.append([
            InlineKeyboardButton(
                text="−",
                callback_data=f"cart:decrease:{category_key}:{page}:{sku}",
            ),
            InlineKeyboardButton(
                text=middle_label,
                callback_data=f"catalog:info:{sku}",
            ),
            InlineKeyboardButton(
                text="+",
                callback_data=f"cart:add:{category_key}:{page}:{sku}",
            ),
        ])

    last_page = max((total - 1) // page_size, 0)
    navigation = []

    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️",
                callback_data=f"products:{category_key}:{page - 1}",
            )
        )
    if page < last_page:
        navigation.append(
            InlineKeyboardButton(
                text="➡️",
                callback_data=f"products:{category_key}:{page + 1}",
            )
        )

    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(text="🛒 Корзина", callback_data="cart:view")])
    rows.append(
        [InlineKeyboardButton(text="⬅ Назад", callback_data="catalog")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
