import asyncio
import logging

from database.repositories.orders import (
    begin_order_cancellation,
    finish_order_cancellation,
    restore_order_after_cancellation_failure,
)
from services.moysklad_orders import release_customer_order_reservation
from services.order_notifications import dispatch_pending_order_notifications


logger = logging.getLogger(__name__)
_cancellation_lock = asyncio.Lock()


class OrderCancellationError(Exception):
    """The order could not be cancelled in its current state."""


def _seller_cancellation_message(order, items):
    lines = [
        f"❌ Покупатель отменил заказ {order.id[:8]}",
        f"Покупатель: {order.buyer_name}",
        f"Телефон: {order.buyer_phone}",
    ]
    if order.buyer_username:
        lines.append(f"Telegram: @{order.buyer_username.lstrip('@')}")
    lines.append("\nСостав заказа:")
    lines.extend(
        f"• {item.product_name} — {item.quantity} шт."
        for item in items
    )
    if order.moysklad_order_name:
        lines.append(f"\nЗаказ в МойСклад: {order.moysklad_order_name}")
    elif order.moysklad_order_id:
        lines.append(f"\nID заказа в МойСклад: {order.moysklad_order_id}")
    lines.append("Резерв в МойСклад снят.")
    return "\n".join(lines)


async def cancel_order(order_id: str, telegram_id: int, bot) -> bool:
    """Cancel an active buyer order and queue a reliable seller notification."""
    async with _cancellation_lock:
        return await _cancel_order(order_id, telegram_id, bot)


async def _cancel_order(order_id: str, telegram_id: int, bot) -> bool:
    previous_status, snapshot = await begin_order_cancellation(order_id, telegram_id)
    if snapshot is None:
        if previous_status is None:
            raise OrderCancellationError("Заказ не найден или принадлежит другому пользователю.")
        if previous_status == "cancelling":
            raise OrderCancellationError("Отмена этого заказа уже выполняется.")
        if previous_status == "cancelled":
            raise OrderCancellationError("Этот заказ уже отменён.")
        raise OrderCancellationError("Этот заказ уже нельзя отменить через бота.")

    order, items, recipient_chat_id = snapshot
    if recipient_chat_id is None:
        await restore_order_after_cancellation_failure(order_id, previous_status)
        raise OrderCancellationError("Не найден чат продавца для уведомления об отмене.")

    try:
        await asyncio.to_thread(
            release_customer_order_reservation,
            order.moysklad_order_id,
        )
    except Exception as error:
        await restore_order_after_cancellation_failure(order_id, previous_status)
        logger.warning("Could not release cancelled order reservation (%s)", type(error).__name__)
        raise OrderCancellationError(
            "Не удалось снять резерв в МойСклад. Заказ оставлен активным; попробуйте позже."
        ) from None

    notification_saved = await finish_order_cancellation(
        order_id,
        recipient_chat_id=recipient_chat_id,
        message_text=_seller_cancellation_message(order, items),
    )
    if not notification_saved:
        raise OrderCancellationError(
            "Резерв снят, но не удалось сохранить уведомление продавцу. Обратитесь к продавцу."
        )

    sent = await dispatch_pending_order_notifications(
        bot=bot,
        only_order_id=order_id,
        notify_buyer=False,
    )
    return order_id in sent
