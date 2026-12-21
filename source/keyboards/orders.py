from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def cancellation_confirmation_keyboard(order_id: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, отменить",
                    callback_data=f"order:confirm_cancel:{order_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Оставить заказ",
                    callback_data=f"order:keep:{order_id}",
                )
            ],
        ]
    )


def active_order_keyboard(order_id: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Отменить заказ",
                    callback_data=f"order:cancel:{order_id}",
                )
            ],
            [InlineKeyboardButton(text="Открыть корзину", callback_data="cart:view")],
        ]
    )


def after_cancellation_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть каталог", callback_data="catalog")]
        ]
    )
