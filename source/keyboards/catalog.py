from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from catalog_data import CATEGORIES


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
    position = 0
    for product in products:
        sku = product.get("sku")
        if not sku:
            continue
        position += 1
        quantity = cart_quantities.get(sku, 0)
        rows.append([
            InlineKeyboardButton(
                text="−",
                callback_data=f"catalog:decrease:{category_key}:{page}:{sku}",
            ),
            InlineKeyboardButton(
                text=f"{position} · {quantity} шт.",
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
