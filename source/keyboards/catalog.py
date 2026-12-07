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
