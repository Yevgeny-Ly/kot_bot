from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def generation_cart_item_keyboard(page, sku):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="−",
                    callback_data=f"cart:decrease:{page}:{sku}",
                ),
                InlineKeyboardButton(
                    text="+",
                    callback_data=f"cart:increase:{page}:{sku}",
                ),
                InlineKeyboardButton(
                    text="🗑",
                    callback_data=f"cart:remove:{page}:{sku}",
                ),
            ]
        ]
    )


def generation_cart_summary_keyboard(page, total, page_size):
    rows = []
    last_page = max((total - 1) // page_size, 0)
    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️ Предыдущая",
                callback_data=f"cart:page:{page - 1}",
            )
        )
    if page < last_page:
        navigation.append(
            InlineKeyboardButton(
                text="Следующая ➡️",
                callback_data=f"cart:page:{page + 1}",
            )
        )
    if navigation:
        rows.append(navigation)
    if total > 0:
        rows.append(
            [InlineKeyboardButton(text="Оформить заказ", callback_data="cart:checkout")]
        )
    rows.append([InlineKeyboardButton(text="⬅ В каталог", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
