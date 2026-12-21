import asyncio
import logging

from database.repositories.orders import (
    list_due_order_notifications,
    mark_order_notification_failed,
    mark_order_notification_sent,
)


logger = logging.getLogger(__name__)
_dispatch_lock = asyncio.Lock()


async def dispatch_pending_order_notifications(
    bot,
    only_order_id: str | None = None,
    *,
    notify_buyer=True,
):
    sent_order_ids = set()
    async with _dispatch_lock:
        try:
            notifications = await list_due_order_notifications(order_id=only_order_id)
        except Exception as error:
            logger.warning("Could not load order notifications (%s)", type(error).__name__)
            return sent_order_ids

        for notification, buyer_telegram_id, order_status in notifications:
            try:
                await bot.send_message(
                    notification.recipient_chat_id,
                    notification.message_text,
                )
            except Exception as error:
                await mark_order_notification_failed(
                    notification.order_id,
                    type(error).__name__,
                )
                logger.warning(
                    "Order notification delivery failed (%s)",
                    type(error).__name__,
                )
            else:
                await mark_order_notification_sent(notification.order_id)
                sent_order_ids.add(notification.order_id)
                if notify_buyer and order_status != "cancelled":
                    try:
                        await bot.send_message(
                            buyer_telegram_id,
                            "Заказ отправлен продавцу.",
                        )
                    except Exception as error:
                        logger.warning(
                            "Order confirmation delivery failed (%s)",
                            type(error).__name__,
                        )
    return sent_order_ids


async def order_notification_worker(bot, interval_seconds: int = 30):
    while True:
        try:
            await dispatch_pending_order_notifications(bot)
        except Exception as error:
            logger.warning("Order notification worker failed (%s)", type(error).__name__)
        await asyncio.sleep(interval_seconds)
