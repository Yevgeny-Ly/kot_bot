import logging
from decimal import Decimal

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.repositories.cart import (
    change_cart_quantity,
    list_cart_items,
    remove_cart_item,
)
from database.repositories.orders import get_pending_reservation_order
from keyboards.cart import generation_cart_keyboard
from services.chat_screens import edit_screen, send_screen
from services.moysklad import get_catalog_products_by_sku
from services.moysklad_client import MoySkladError
from services.order_checkout import CheckoutError, CheckoutPending, checkout_cart
from services.pricing import format_price
from settings import settings


router = Router()
logger = logging.getLogger(__name__)


def _empty_cart_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть каталог", callback_data="catalog")]
        ]
    )


def _checkout_result_keyboard(*, retry=False, order_id=None):
    rows = []
    if retry:
        rows.append(
            [InlineKeyboardButton(text="Повторить оформление", callback_data="cart:checkout")]
        )
    if order_id:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Отменить заказ",
                    callback_data=f"order:cancel:{order_id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="Открыть корзину", callback_data="cart:view")])
    rows.append([InlineKeyboardButton(text="Каталог", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_cart_page(message, telegram_id: int, page: int):
    items = await list_cart_items(telegram_id)
    if not items:
        await edit_screen(
            message,
            "🛒 Корзина пуста.",
            _empty_cart_keyboard(),
            telegram_id,
        )
        return

    try:
        products_by_sku = await get_catalog_products_by_sku()
        catalog_loaded = True
    except MoySkladError as error:
        logger.warning("Could not refresh prices in cart (%s)", type(error).__name__)
        products_by_sku = {}
        catalog_loaded = False

    page_size = settings.products_per_page
    page_count = max((len(items) + page_size - 1) // page_size, 1)
    page = min(max(page, 0), page_count - 1)
    visible = items[page * page_size : (page + 1) * page_size]
    lines = []
    total_amount = sum(
        (products_by_sku.get(item.sku) or {}).get("price", item.unit_price)
        * item.quantity
        for item in items
    )
    unavailable_count = sum(
        1 for item in items if catalog_loaded and item.sku not in products_by_sku
    )

    for item in visible:
        product = products_by_sku.get(item.sku)
        name = product["name"] if product else item.product_name
        price = product["price"] if product else item.unit_price
        subtotal = price * item.quantity
        lines.append(
            f"• {name} — {item.quantity} × {format_price(price)} = {format_price(subtotal)}"
        )
        if catalog_loaded and product is None:
            lines.append("  ⚠️ Сейчас товара нет в каталоге; наличие нужно проверить.")

    if page_count > 1:
        lines.append(f"\nСтраница {page + 1} из {page_count}.")
    lines.append(f"\nИтого: {format_price(total_amount)}")
    if unavailable_count:
        lines.append("Сумма по отмеченным позициям предварительная.")
    elif not catalog_loaded:
        lines.append("Не удалось обновить каталог; цены могут измениться.")

    text = "🛒 Корзина\n\n" + "\n".join(lines)
    await edit_screen(
        message,
        text,
        generation_cart_keyboard(visible, page, len(items), page_size),
        telegram_id,
    )


@router.message(F.text == "Корзина")
@router.callback_query(F.data == "cart:view")
async def view_cart(update: Message | CallbackQuery):
    if isinstance(update, CallbackQuery):
        await update.answer()
        target = update.message
        telegram_id = update.from_user.id
        if not isinstance(target, Message):
            return
    else:
        telegram_id = update.from_user.id if update.from_user is not None else None
        if telegram_id is None:
            return
        target = await send_screen(update, "Открываю корзину…")

    await _render_cart_page(target, telegram_id, 0)


@router.callback_query(F.data.startswith("cart:"))
async def cart_action(callback: CallbackQuery):
    if callback.data == "cart:checkout":
        await callback.answer("Проверяю наличие и оформляю заказ…")
        if callback.message is None:
            return
        await edit_screen(
            callback.message,
            "Оформляю заказ…",
            InlineKeyboardMarkup(inline_keyboard=[]),
            callback.from_user.id,
        )
        try:
            order_id, notification_sent = await checkout_cart(
                callback.from_user.id,
                callback.bot,
            )
        except CheckoutPending:
            await edit_screen(
                callback.message,
                "Не удалось подтвердить резерв в МойСклад. Корзина сохранена. "
                "Повторите оформление позже; новый заказ не создавайте.",
                _checkout_result_keyboard(retry=True),
                callback.from_user.id,
            )
        except CheckoutError as error:
            await edit_screen(
                callback.message,
                str(error),
                _checkout_result_keyboard(retry=False, order_id=order_id),
                callback.from_user.id,
            )
        except Exception as error:
            logger.exception("Order checkout failed (%s)", type(error).__name__)
            await edit_screen(
                callback.message,
                "Не удалось завершить оформление. Корзина сохранена. "
                "Повторите оформление позже.",
                _checkout_result_keyboard(retry=True),
                callback.from_user.id,
            )
        else:
            text = (
                "Заказ отправлен продавцу."
                if notification_sent
                else "Заказ сохранён, но уведомление продавцу пока не доставлено. "
                "Повторно оформлять его не нужно; бот повторит отправку автоматически."
            )
            await edit_screen(
                callback.message,
                text,
                _checkout_result_keyboard(retry=False),
                callback.from_user.id,
            )
        return

    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer("Не удалось выполнить действие.", show_alert=True)
        return

    action, value = parts[1], parts[2]
    telegram_id = callback.from_user.id

    if action == "page":
        try:
            page = max(int(value), 0)
        except ValueError:
            await callback.answer("Не удалось открыть эту страницу.", show_alert=True)
            return
        await callback.answer()
    elif action in {"increase", "decrease"}:
        try:
            page_text, sku = value.split(":", 1)
            page = max(int(page_text), 0)
        except ValueError:
            await callback.answer("Не удалось изменить количество.", show_alert=True)
            return
        if await get_pending_reservation_order(telegram_id) is not None:
            await callback.answer(
                "Оформление уже начато. Повторите кнопку «Оформить заказ».",
                show_alert=True,
            )
            return
        await change_cart_quantity(
            telegram_id,
            sku,
            1 if action == "increase" else -1,
        )
        await callback.answer()
    elif action == "remove":
        try:
            page_text, sku = value.split(":", 1)
            page = max(int(page_text), 0)
        except ValueError:
            await callback.answer("Не удалось удалить позицию.", show_alert=True)
            return
        if await get_pending_reservation_order(telegram_id) is not None:
            await callback.answer(
                "Оформление уже начато. Повторите кнопку «Оформить заказ».",
                show_alert=True,
            )
            return
        await remove_cart_item(telegram_id, sku)
        await callback.answer("Позиция удалена")
    else:
        await callback.answer("Это действие не поддерживается.", show_alert=True)
        return

    if callback.message is not None:
        await _render_cart_page(callback.message, telegram_id, page)
