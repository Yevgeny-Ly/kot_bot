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


def generation_products_keyboard(category_key, page, total, page_size):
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

    rows = [navigation] if navigation else []
    rows.append(
        [InlineKeyboardButton(text="⬅ Назад", callback_data="catalog")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
