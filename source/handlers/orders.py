import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery

from database.repositories.orders import get_order_snapshot
from keyboards.orders import (
    active_order_keyboard,
    after_cancellation_keyboard,
    cancellation_confirmation_keyboard,
)
from services.chat_screens import edit_screen
from services.order_cancellation import OrderCancellationError, cancel_order
from services.pricing import format_price


router = Router()
logger = logging.getLogger(__name__)


def _order_summary(order, items):
    lines = [f"• {item.product_name} — {item.quantity} шт." for item in items]
    return "\n".join(
        [
            f"Заказ {order.id[:8]}",
            *lines,
            f"Итого: {format_price(order.total_amount)}",
        ]
    )


@router.callback_query(F.data.startswith("order:"))
async def order_action(callback: CallbackQuery):
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3 or callback.message is None:
        await callback.answer("Не удалось выполнить действие.", show_alert=True)
        return

    _, action, order_id = parts
    snapshot = await get_order_snapshot(order_id)
    if snapshot is None or snapshot[0].telegram_id != callback.from_user.id:
        await callback.answer("Заказ не найден.", show_alert=True)
        return
    order, items = snapshot

    if action == "cancel":
        if order.status not in ("pending_notification", "sent", "cancelling"):
            message = "Этот заказ уже нельзя отменить через бота."
            if order.status == "cancelled":
                message = "Этот заказ уже отменён."
            await callback.answer(message, show_alert=True)
            return
        await callback.answer()
        await edit_screen(
            callback.message,
            "Подтвердите отмену заказа.\n\n" + _order_summary(order, items),
            cancellation_confirmation_keyboard(order_id),
            callback.from_user.id,
        )
        return

    if action == "keep":
        if order.status not in ("pending_notification", "sent", "cancelling"):
            await callback.answer("Статус заказа изменился.", show_alert=True)
            return
        await callback.answer("Заказ оставлен активным")
        await edit_screen(
            callback.message,
            "Заказ оставлен активным.\n\n" + _order_summary(order, items),
            active_order_keyboard(order_id),
            callback.from_user.id,
        )
        return

    if action == "confirm_cancel":
        await callback.answer("Отменяю заказ…")
        await edit_screen(
            callback.message,
            "Отменяю заказ и снимаю резерв…",
            None,
            callback.from_user.id,
        )
        try:
            seller_notified = await cancel_order(
                order_id,
                callback.from_user.id,
                callback.bot,
            )
        except OrderCancellationError as error:
            await edit_screen(
                callback.message,
                str(error),
                active_order_keyboard(order_id),
                callback.from_user.id,
            )
        except Exception as error:
            logger.exception("Order cancellation failed (%s)", type(error).__name__)
            await edit_screen(
                callback.message,
                "Не удалось завершить отмену. Обновите экран заказа и попробуйте ещё раз.",
                active_order_keyboard(order_id),
                callback.from_user.id,
            )
        else:
            text = "Заказ отменён, резерв снят."
            if seller_notified:
                text += " Продавец уведомлён."
            else:
                text += " Уведомление продавцу отправляется автоматически."
            await edit_screen(
                callback.message,
                text,
                after_cancellation_keyboard(),
                callback.from_user.id,
            )
        return

    await callback.answer("Это действие не поддерживается.", show_alert=True)
