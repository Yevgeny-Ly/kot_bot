import asyncio
import logging
from datetime import datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from database.repositories.cart import list_cart_items
from database.repositories.orders import (
    create_pending_order,
    get_order_snapshot,
    get_pending_reservation_order,
    get_registered_user,
    get_user_by_username,
    is_order_notification_sent,
    mark_order_ready_for_notification,
    mark_order_failed,
    sum_egor_reserved,
    update_pending_order_allocations,
)
from services.moysklad import get_fresh_catalog_products_by_sku
from services.moysklad_client import MoySkladError
from services.moysklad_orders import (
    create_or_get_customer_order,
    get_customer_order,
)
from services.order_notifications import dispatch_pending_order_notifications
from services.pricing import format_price
from settings import settings


logger = logging.getLogger(__name__)
_checkout_lock = asyncio.Lock()


class CheckoutError(Exception):
    """An order cannot be submitted in its current state."""


class CheckoutPending(Exception):
    """The order is saved locally and can be safely retried."""


def _business_now():
    return datetime.now(ZoneInfo(settings.business_timezone))


def _ensure_ordering_is_open(now):
    if not settings.order_start_hour <= now.hour < settings.order_end_hour:
        raise CheckoutError("Заказы принимаются ежедневно с 09:00 до 18:00 по Москве.")


def _allocate_quantities(entries, products_by_sku, egor_reserved):
    unavailable = [
        entry.get("name") or entry["sku"]
        for entry in entries
        if entry["sku"] not in products_by_sku
    ]
    if unavailable:
        names = "\n".join(f"• {name}" for name in unavailable)
        raise CheckoutError(
            "Эти товары больше недоступны:\n"
            f"{names}\n\n"
            "Удалите их из корзины и повторите оформление заказа."
        )
    allocations = {}
    for entry in entries:
        sku = entry["sku"]
        quantity = int(entry["quantity"])
        product = products_by_sku.get(sku)

        raw_moysklad_stock = Decimal(str(product.get("moysklad_stock", 0)))
        moysklad_stock = max(int(raw_moysklad_stock), 0)
        egor_stock = min(
            max(int(Decimal(str(product.get("egor_stock", 0)))), 0),
            settings.egor_external_stock_limit,
        )
        egor_available = max(egor_stock - egor_reserved.get(sku, 0), 0)
        moysklad_quantity = min(quantity, moysklad_stock)
        egor_quantity = quantity - moysklad_quantity

        if moysklad_quantity and not (
            product.get("moysklad_meta_href")
            and product.get("moysklad_meta_type")
            and product.get("moysklad_store_id")
        ):
            raise CheckoutError(
                "Не удалось подготовить резерв в МойСклад. Попробуйте позже."
            )
        if egor_quantity > egor_available:
            raise CheckoutError(
                "Для одного или нескольких товаров сейчас недостаточно доступного количества. "
                "Уменьшите количество в корзине и попробуйте снова."
            )

        allocations[sku] = {
            "moysklad_quantity": moysklad_quantity,
            "egor_quantity": egor_quantity,
            "moysklad_store_id": product.get("moysklad_store_id"),
            "moysklad_meta_href": product.get("moysklad_meta_href"),
            "moysklad_meta_type": product.get("moysklad_meta_type"),
        }
    return allocations


def _seller_message(order, items):
    lines = [
        f"🛒 Новый заказ {order.id[:8]}",
        f"Покупатель: {order.buyer_name}",
        f"Телефон: {order.buyer_phone}",
    ]
    if order.buyer_username:
        lines.append(f"Telegram: @{order.buyer_username.lstrip('@')}")
    lines.append("")

    total = Decimal("0")
    for item in items:
        line_total = Decimal(item.unit_price) * item.quantity
        total += line_total
        name = " ".join(item.product_name.split())
        lines.append(
            f"• {name} — {item.quantity} × {format_price(item.unit_price)} "
            f"= {format_price(line_total)}"
        )
        lines.append(
            f"  МойСклад: {item.moysklad_quantity}; Егор: {item.egor_quantity}"
        )

    lines.extend(("", f"Итого: {format_price(total)}"))
    if order.moysklad_order_name:
        order_name = " ".join(order.moysklad_order_name.split())[:64]
        lines.append(f"Заказ в МойСклад: {order_name}")
    elif order.moysklad_order_id:
        lines.append(f"Заказ в МойСклад: {order.moysklad_order_id[:36]}")
    message = "\n".join(lines)
    if len(message) > 3900:
        raise CheckoutError(
            "В корзине слишком много текста для одной заявки. Уменьшите число позиций и оформите заказ частями."
        )
    return message


def _entries_for_order(items):
    return [
        {"sku": item.sku, "quantity": item.quantity, "name": item.product_name}
        for item in items
    ]


async def _refresh_allocations(order, items):
    today = _business_now().date().isoformat()
    if order.business_date != today:
        await mark_order_failed(order.id)
        raise CheckoutError(
            "Не удалось подтвердить резерв в день оформления. Вернитесь в корзину и оформите заказ заново."
        )
    try:
        products = await get_fresh_catalog_products_by_sku()
    except MoySkladError as error:
        logger.warning("Fresh catalog unavailable at checkout (%s)", type(error).__name__)
        if error.retryable:
            raise CheckoutPending from None
        await mark_order_failed(order.id)
        raise CheckoutError(
            "Не удалось подтвердить наличие в МойСклад. Корзина сохранена; проверьте её и попробуйте снова."
        ) from None

    reserved = await sum_egor_reserved(
        order.business_date,
        exclude_order_id=order.id,
    )
    try:
        allocations = _allocate_quantities(
            _entries_for_order(items),
            products,
            reserved,
        )
    except CheckoutError:
        await mark_order_failed(order.id)
        raise
    await update_pending_order_allocations(order.id, allocations)
    snapshot = await get_order_snapshot(order.id)
    return snapshot[0], snapshot[1]


async def _submit_pending_order(
    order,
    items,
    seller_chat_id,
    bot,
    *,
    stock_prechecked=False,
):
    try:
        _seller_message(order, items)
    except CheckoutError:
        await mark_order_failed(order.id)
        raise
    try:
        moysklad_order = await asyncio.to_thread(
            get_customer_order,
            order.id,
        )
        if moysklad_order is None:
            if not stock_prechecked:
                order, items = await _refresh_allocations(order, items)
            moysklad_order = await asyncio.to_thread(
                create_or_get_customer_order,
                order.id,
                order.buyer_name,
                order.buyer_phone,
                items,
            )
    except CheckoutError:
        raise
    except CheckoutPending:
        raise
    except MoySkladError as error:
        logger.warning("MoySklad order creation failed (%s)", type(error).__name__)
        if error.retryable:
            raise CheckoutPending from None
        await mark_order_failed(order.id)
        raise CheckoutError(
            "МойСклад не принял заказ. Резерв не подтверждён; корзина сохранена. Проверьте её и попробуйте позже."
        ) from None

    order, items = await get_order_snapshot(order.id)
    message_text = _seller_message(order, items)
    cart_snapshot = {item.sku: item.quantity for item in items}
    await mark_order_ready_for_notification(
        order.id,
        moysklad_order_id=(moysklad_order or {}).get("id"),
        moysklad_order_name=(moysklad_order or {}).get("name"),
        recipient_chat_id=seller_chat_id,
        message_text=message_text,
        cart_snapshot=cart_snapshot,
    )
    sent = await dispatch_pending_order_notifications(
        bot,
        only_order_id=order.id,
        notify_buyer=False,
    )
    delivered = order.id in sent or await is_order_notification_sent(order.id)
    return order.id, delivered


async def checkout_cart(telegram_id: int, bot):
    async with _checkout_lock:
        seller = await get_user_by_username(settings.seller_username)
        if seller is None:
            raise CheckoutError(
                "Не найден аккаунт получателя заявки. Обратитесь к продавцу."
            )

        pending = await get_pending_reservation_order(telegram_id)
        if pending is not None:
            return await _submit_pending_order(
                pending[0],
                pending[1],
                seller["telegram_id"],
                bot,
            )

        now = _business_now()
        _ensure_ordering_is_open(now)
        user = await get_registered_user(telegram_id)
        if user is None:
            raise CheckoutError("Сначала зарегистрируйтесь через команду /start.")

        cart_items = await list_cart_items(telegram_id)
        if not cart_items:
            raise CheckoutError("Корзина пуста.")

        try:
            products_by_sku = await get_fresh_catalog_products_by_sku()
        except MoySkladError as error:
            logger.warning("Fresh catalog unavailable at checkout (%s)", type(error).__name__)
            raise CheckoutError(
                "Не удалось проверить наличие. Заказ не оформлен; попробуйте позже."
            ) from None

        business_date = now.date().isoformat()
        egor_reserved = await sum_egor_reserved(business_date)
        entries = _entries_for_order(cart_items)
        allocations = _allocate_quantities(entries, products_by_sku, egor_reserved)

        items_data = []
        total_amount = Decimal("0")
        for item in cart_items:
            product = products_by_sku[item.sku]
            price = Decimal(product["price"])
            line_total = price * item.quantity
            total_amount += line_total
            items_data.append(
                {
                    "sku": item.sku,
                    "product_name": product["name"],
                    "quantity": item.quantity,
                    "unit_price": price,
                    "line_total": line_total,
                    **allocations[item.sku],
                }
            )

        order_id = str(uuid4())
        order_data = {
            "id": order_id,
            "telegram_id": telegram_id,
            "buyer_name": user["fullname"],
            "buyer_phone": user["phone_number"],
            "buyer_username": user["username"],
            "business_date": business_date,
            "total_amount": total_amount,
        }
        order_id, _created = await create_pending_order(order_data, items_data)
        snapshot = await get_order_snapshot(order_id)
        if snapshot is None:
            raise CheckoutError("Не удалось сохранить заказ. Корзина не изменена.")
        return await _submit_pending_order(
            snapshot[0],
            snapshot[1],
            seller["telegram_id"],
            bot,
            stock_prechecked=True,
        )
