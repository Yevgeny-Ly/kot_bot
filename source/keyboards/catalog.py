from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def generation_catalog_keyboard(catalog):
    keyboard = InlineKeyboardMarkup(inline_keyboard = [])

    for category_callback, category in catalog.items():
        keyboard.inline_keyboard.append(
            [
                InlineKeyboardButton(
                    text = category["text"],
                    callback_data = f"category:{ category_callback }"
                )
            ]
        )

    return keyboard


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
