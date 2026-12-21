import time
from datetime import datetime

from sqlalchemy import delete, func, select

from database import session_maker
from database.models.cart_item import CartItem
from database.models.order import Order
from database.models.order_item import OrderItem
from database.models.order_notification import OrderNotification
from database.models.user import User


ACTIVE_ORDER_STATUSES = (
    "pending_reservation",
    "pending_notification",
    "sent",
    "cancelling",
)


async def get_registered_user(telegram_id: int):
    async with session_maker() as session:
        user = await session.scalar(
            select(User).where(
                User.telegram_id == telegram_id,
                User.phone_number.is_not(None),
            )
        )
        if user is None:
            return None
        return {
            "telegram_id": user.telegram_id,
            "username": user.username,
            "fullname": user.fullname,
            "phone_number": user.phone_number,
        }


async def get_user_by_username(username: str):
    async with session_maker() as session:
        user = await session.scalar(
            select(User).where(func.lower(User.username) == username.casefold())
        )
        if user is None:
            return None
        return {"telegram_id": user.telegram_id, "username": user.username}


async def get_order_snapshot(order_id: str):
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is None:
            return None
        items = await session.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == order_id)
            .order_by(OrderItem.product_name, OrderItem.sku)
        )
        return order, list(items.all())


async def begin_order_cancellation(order_id: str, telegram_id: int):
    """Lock an active order for cancellation and return its snapshot."""
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is None or order.telegram_id != telegram_id:
            return None, None
        if order.status not in ("pending_notification", "sent", "cancelling"):
            return order.status, None

        previous_status = order.status
        order.status = "cancelling"
        await session.commit()

        items = await session.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == order_id)
            .order_by(OrderItem.product_name, OrderItem.sku)
        )
        notification = await session.get(OrderNotification, order_id)
        recipient_chat_id = (
            notification.recipient_chat_id if notification is not None else None
        )
        return previous_status, (order, list(items.all()), recipient_chat_id)


async def finish_order_cancellation(
    order_id: str,
    *,
    recipient_chat_id: int,
    message_text: str,
):
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is None or order.status != "cancelling":
            return False
        order.status = "cancelled"
        notification = await session.get(OrderNotification, order_id)
        if notification is None:
            notification = OrderNotification(
                order_id=order_id,
                recipient_chat_id=recipient_chat_id,
                message_text=message_text,
                status="pending",
                next_attempt_at=0,
            )
            session.add(notification)
        else:
            notification.recipient_chat_id = recipient_chat_id
            notification.message_text = message_text
            notification.status = "pending"
            notification.attempts = 0
            notification.next_attempt_at = 0
            notification.last_error = None
            notification.sent_at = None
        await session.commit()
        return True


async def restore_order_after_cancellation_failure(
    order_id: str,
    previous_status: str,
):
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is None or order.status != "cancelling":
            return
        notification = await session.get(OrderNotification, order_id)
        order.status = (
            "sent"
            if notification is not None and notification.status == "sent"
            else previous_status
        )
        await session.commit()


async def get_pending_reservation_order(telegram_id: int):
    async with session_maker() as session:
        order = await session.scalar(
            select(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.status == "pending_reservation",
            )
            .order_by(Order.created_at.desc())
            .limit(1)
        )
        if order is None:
            return None
        items = await session.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == order.id)
            .order_by(OrderItem.product_name, OrderItem.sku)
        )
        return order, list(items.all())


async def create_pending_order(order_data: dict, item_data: list[dict]):
    async with session_maker() as session:
        existing = await session.scalar(
            select(Order)
            .where(
                Order.telegram_id == order_data["telegram_id"],
                Order.status == "pending_reservation",
            )
            .order_by(Order.created_at.desc())
            .limit(1)
        )
        if existing is not None:
            return existing.id, False

        order = Order(**order_data, status="pending_reservation")
        session.add(order)
        session.add_all(
            OrderItem(order_id=order.id, **item) for item in item_data
        )
        await session.commit()
        return order.id, True


async def update_pending_order_allocations(order_id: str, allocations: dict[str, dict]):
    async with session_maker() as session:
        for sku, allocation in allocations.items():
            item = await session.get(OrderItem, (order_id, sku))
            if item is None:
                continue
            item.moysklad_quantity = allocation["moysklad_quantity"]
            item.egor_quantity = allocation["egor_quantity"]
            item.moysklad_store_id = allocation.get("moysklad_store_id")
            item.moysklad_meta_href = allocation.get("moysklad_meta_href")
            item.moysklad_meta_type = allocation.get("moysklad_meta_type")
        await session.commit()


async def sum_egor_reserved(business_date: str, *, exclude_order_id: str | None = None):
    async with session_maker() as session:
        statement = (
            select(OrderItem.sku, func.sum(OrderItem.egor_quantity))
            .join(Order, Order.id == OrderItem.order_id)
            .where(
                Order.business_date == business_date,
                Order.status.in_(ACTIVE_ORDER_STATUSES),
            )
            .group_by(OrderItem.sku)
        )
        if exclude_order_id is not None:
            statement = statement.where(Order.id != exclude_order_id)
        return {
            sku: int(quantity or 0)
            for sku, quantity in (await session.execute(statement)).all()
        }


async def mark_order_ready_for_notification(
    order_id: str,
    *,
    moysklad_order_id: str | None,
    moysklad_order_name: str | None,
    recipient_chat_id: int,
    message_text: str,
    cart_snapshot: dict[str, int],
):
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is None:
            raise RuntimeError("Заказ не найден")
        if order.status in ("pending_notification", "sent"):
            return
        order.status = "pending_notification"
        order.moysklad_order_id = moysklad_order_id
        order.moysklad_order_name = moysklad_order_name
        notification = await session.get(OrderNotification, order_id)
        if notification is None:
            session.add(
                OrderNotification(
                    order_id=order_id,
                    recipient_chat_id=recipient_chat_id,
                    message_text=message_text,
                    status="pending",
                    next_attempt_at=0,
                )
            )
        for sku, quantity in cart_snapshot.items():
            await session.execute(
                delete(CartItem).where(
                    CartItem.telegram_id == order.telegram_id,
                    CartItem.sku == sku,
                    CartItem.quantity == quantity,
                )
            )
        await session.commit()


async def mark_order_failed(order_id: str):
    async with session_maker() as session:
        order = await session.get(Order, order_id)
        if order is not None and order.status == "pending_reservation":
            order.status = "failed"
            await session.commit()


async def list_due_order_notifications(limit: int = 20, order_id: str | None = None):
    now = int(time.time())
    async with session_maker() as session:
        statement = (
            select(OrderNotification, Order.telegram_id)
            .join(Order, Order.id == OrderNotification.order_id)
            .where(
                OrderNotification.status == "pending",
                OrderNotification.next_attempt_at <= now,
                Order.status.in_(("pending_notification", "cancelled")),
            )
            .order_by(Order.created_at)
            .limit(limit)
        )
        if order_id is not None:
            statement = statement.where(OrderNotification.order_id == order_id)
        statement = statement.add_columns(Order.status)
        result = await session.execute(statement)
        return list(result.all())


async def mark_order_notification_sent(order_id: str):
    async with session_maker() as session:
        notification = await session.get(OrderNotification, order_id)
        order = await session.get(Order, order_id)
        if notification is None or order is None:
            return
        notification.status = "sent"
        notification.sent_at = datetime.utcnow()
        notification.last_error = None
        if order.status == "pending_notification":
            order.status = "sent"
        await session.commit()


async def is_order_notification_sent(order_id: str):
    async with session_maker() as session:
        notification = await session.get(OrderNotification, order_id)
        return notification is not None and notification.status == "sent"


async def mark_order_notification_failed(order_id: str, error_name: str):
    async with session_maker() as session:
        notification = await session.get(OrderNotification, order_id)
        if notification is None:
            return
        notification.attempts += 1
        notification.last_error = error_name[:128]
        delay = min(30 * (2 ** min(notification.attempts - 1, 6)), 1800)
        notification.next_attempt_at = int(time.time()) + delay
        await session.commit()
