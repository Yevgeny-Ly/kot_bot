import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.repositories.cart import (
    change_cart_quantity,
    list_cart_items,
    remove_cart_item,
)
from database.repositories.chat_messages import (
    forget_messages_by_kind_prefix,
    forget_screen,
    get_message_id,
    list_message_ids_by_kind_prefix,
    save_message_id,
)
from database.repositories.orders import get_pending_reservation_order
from keyboards.cart import (
    generation_cart_item_keyboard,
    generation_cart_summary_keyboard,
)
from services.chat_screens import delete_user_message, edit_screen
from services.moysklad import get_catalog_products_by_sku
from services.moysklad_client import MoySkladError
from services.order_checkout import CheckoutError, CheckoutPending, checkout_cart
from services.pricing import format_price
from settings import settings


router = Router()
logger = logging.getLogger(__name__)
_CART_MESSAGE_KIND_PREFIX = "cart_"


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


async def _clear_cart_cards(bot, chat_id: int, telegram_id: int):
    message_ids = await list_message_ids_by_kind_prefix(
        chat_id, telegram_id, _CART_MESSAGE_KIND_PREFIX
    )
    for message_id in message_ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError as error:
            logger.debug("Could not delete cart card (%s)", type(error).__name__)
    await forget_messages_by_kind_prefix(
        chat_id, telegram_id, _CART_MESSAGE_KIND_PREFIX
    )


async def _clear_cart_screen(bot, chat_id: int, telegram_id: int):
    message_id = await get_message_id(chat_id, telegram_id, "screen")
    if message_id is not None:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError as error:
            logger.debug("Could not delete previous cart summary (%s)", type(error).__name__)
    await forget_screen(chat_id, telegram_id)


async def _load_cart_state(telegram_id: int):
    items = await list_cart_items(telegram_id)
    try:
        products_by_sku = await get_catalog_products_by_sku() if items else {}
        catalog_loaded = True
    except MoySkladError as error:
        logger.warning("Could not refresh prices in cart (%s)", type(error).__name__)
        products_by_sku = {}
        catalog_loaded = False

    total_amount = sum(
        (products_by_sku.get(item.sku) or {}).get("price", item.unit_price)
        * item.quantity
        for item in items
    )
    unavailable_count = sum(
        1 for item in items if catalog_loaded and item.sku not in products_by_sku
    )
    return items, products_by_sku, catalog_loaded, total_amount, unavailable_count


def _cart_item_text(item, product, catalog_loaded):
    name = product["name"] if product else item.product_name
    price = product["price"] if product else item.unit_price
    subtotal = price * item.quantity
    text = f"{name}\n{item.quantity} × {format_price(price)} = {format_price(subtotal)}"
    if catalog_loaded and product is None:
        text += "\n⚠️ Сейчас товара нет в каталоге; наличие нужно проверить."
    return text


def _cart_summary_text(
    items,
    catalog_loaded,
    total_amount,
    unavailable_count,
    page,
    page_size,
):
    if not items:
        return "🛒 Корзина пуста."
    page_count = max((len(items) + page_size - 1) // page_size, 1)
    summary = f"🛒 Итого: {format_price(total_amount)}"
    if page_count > 1:
        summary += f"\nСтраница {page + 1} из {page_count}."
    if unavailable_count:
        summary += "\nСумма по отмеченным позициям предварительная."
    elif not catalog_loaded:
        summary += "\nНе удалось обновить каталог; цены могут измениться."
    return summary


async def _render_cart_page(bot, chat_id: int, telegram_id: int, page: int):
    (
        items,
        products_by_sku,
        catalog_loaded,
        total_amount,
        unavailable_count,
    ) = await _load_cart_state(telegram_id)
    page_size = settings.products_per_page
    page_count = max((len(items) + page_size - 1) // page_size, 1)
    page = min(max(page, 0), page_count - 1)
    visible = items[page * page_size : (page + 1) * page_size]

    await _clear_cart_cards(bot, chat_id, telegram_id)
    await _clear_cart_screen(bot, chat_id, telegram_id)

    for index, item in enumerate(visible):
        product = products_by_sku.get(item.sku)
        sent = await bot.send_message(
            chat_id,
            _cart_item_text(item, product, catalog_loaded),
            reply_markup=generation_cart_item_keyboard(page, item.sku),
        )
        await save_message_id(
            chat_id,
            telegram_id,
            f"cart_{index:010d}",
            sent.message_id,
        )

    summary = _cart_summary_text(
        items,
        catalog_loaded,
        total_amount,
        unavailable_count,
        page,
        page_size,
    )
    summary_message = await bot.send_message(
        chat_id,
        summary,
        reply_markup=generation_cart_summary_keyboard(page, len(items), page_size),
    )
    await save_message_id(chat_id, telegram_id, "screen", summary_message.message_id)


async def _update_cart_card(callback: CallbackQuery, page: int, sku: str):
    chat_id = callback.message.chat.id
    telegram_id = callback.from_user.id
    (
        items,
        products_by_sku,
        catalog_loaded,
        total_amount,
        unavailable_count,
    ) = await _load_cart_state(telegram_id)
    page_size = settings.products_per_page
    page_count = max((len(items) + page_size - 1) // page_size, 1)
    if page >= page_count:
        await _render_cart_page(callback.bot, chat_id, telegram_id, page_count - 1)
        return

    item = next((cart_item for cart_item in items if cart_item.sku == sku), None)
    if item is None:
        try:
            await callback.message.delete()
        except TelegramAPIError as error:
            logger.debug("Could not delete removed cart card (%s)", type(error).__name__)
    else:
        await callback.message.edit_text(
            _cart_item_text(item, products_by_sku.get(sku), catalog_loaded),
            reply_markup=generation_cart_item_keyboard(page, sku),
        )

    summary_id = await get_message_id(chat_id, telegram_id, "screen")
    if summary_id is None:
        await _render_cart_page(callback.bot, chat_id, telegram_id, page)
        return
    summary = _cart_summary_text(
        items,
        catalog_loaded,
        total_amount,
        unavailable_count,
        page,
        page_size,
    )
    await callback.bot.edit_message_text(
        chat_id=chat_id,
        message_id=summary_id,
        text=summary,
        reply_markup=generation_cart_summary_keyboard(page, len(items), page_size),
    )


@router.message(F.text == "Корзина")
@router.callback_query(F.data == "cart:view")
async def view_cart(update: Message | CallbackQuery):
    if isinstance(update, CallbackQuery):
        await update.answer()
        if update.message is None:
            return
        chat_id = update.message.chat.id
        telegram_id = update.from_user.id
        bot = update.bot
    else:
        if update.from_user is None:
            return
        chat_id = update.chat.id
        telegram_id = update.from_user.id
        bot = update.bot
        await delete_user_message(update)

    await _render_cart_page(bot, chat_id, telegram_id, 0)


@router.callback_query(F.data.startswith("cart:"))
async def cart_action(callback: CallbackQuery):
    if callback.data == "cart:checkout":
        await callback.answer("Проверяю наличие и оформляю заказ…")
        if callback.message is None:
            return
        await _clear_cart_cards(callback.bot, callback.message.chat.id, callback.from_user.id)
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
                _checkout_result_keyboard(retry=False),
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
                _checkout_result_keyboard(retry=False, order_id=order_id),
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
        if callback.message is not None:
            await _render_cart_page(
                callback.bot,
                callback.message.chat.id,
                telegram_id,
                page,
            )
        return
    elif action in {"increase", "decrease", "remove"}:
        try:
            page_text, sku = value.split(":", 1)
            page = max(int(page_text), 0)
        except ValueError:
            await callback.answer("Не удалось изменить позицию.", show_alert=True)
            return
        if await get_pending_reservation_order(telegram_id) is not None:
            await callback.answer(
                "Оформление уже начато. Повторите кнопку «Оформить заказ».",
                show_alert=True,
            )
            return
        if action == "remove":
            await remove_cart_item(telegram_id, sku)
            await callback.answer("Позиция удалена")
        else:
            await change_cart_quantity(
                telegram_id,
                sku,
                1 if action == "increase" else -1,
            )
            await callback.answer()
    else:
        await callback.answer("Это действие не поддерживается.", show_alert=True)
        return

    if callback.message is not None and action in {"increase", "decrease", "remove"}:
        await _update_cart_card(callback, page, sku)
