import asyncio
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from database.repositories.daily_messages import (
    claim_message, finish_message, pending_recipients, release_message,
    pending_deletions, mark_message_deleted,
)
from settings import settings


logger = logging.getLogger(__name__)
NON_WORKING_DATES = frozenset({
    date(2026, 12, 31),
    date(2027, 1, 1),
    date(2027, 1, 2),
    date(2027, 1, 3),
})
MESSAGES = {
    "morning": (9, """👋 Доброе утро!

Рады видеть вас в Крым Опт Техника 💙
Загляните в каталог, выберите нужные товары и оформите заказ прямо в боте.

🕘 Приём заказов сегодня с 09:00 до 18:00.

Желаем вам продуктивного дня и хороших продаж!"""),
    "evening": (19, """🌙 Уважаемые партнёры, наш рабочий день завершён!

Спасибо за сотрудничество и доверие.

🕘 Завтра с 09:00 мы снова начнём принимать заказы.

Хорошего вечера!"""),
}


def current_message(now: datetime) -> str | None:
    if now.date() in NON_WORKING_DATES:
        return None
    # Do not send a morning greeting after the working day has ended.
    if now.hour >= MESSAGES["evening"][0]:
        return "evening"
    if MESSAGES["morning"][0] <= now.hour < settings.order_end_hour:
        return "morning"
    return None


async def send_daily_messages(bot, now: datetime):
    kind = current_message(now)
    if kind is None:
        return
    date = now.date().isoformat()
    for chat_id in await pending_recipients(date, kind):
        if not await claim_message(date, kind, chat_id):
            continue
        try:
            message = await bot.send_message(chat_id, MESSAGES[kind][1])
        except TelegramRetryAfter as error:
            # Telegram explicitly rejected this request, so it is safe to retry.
            await release_message(date, kind, chat_id)
            await asyncio.sleep(error.retry_after)
        except TelegramForbiddenError:
            await finish_message(date, kind, chat_id, "blocked")
        except Exception as error:
            # Delivery may have succeeded before a network failure. Keep the
            # record to avoid sending a duplicate.
            await finish_message(date, kind, chat_id, "unknown")
            logger.warning("Daily message delivery uncertain (%s)", type(error).__name__)
        else:
            await finish_message(date, kind, chat_id, "sent", message.message_id)
        await asyncio.sleep(0.06)


async def delete_previous_messages(bot):
    for chat_id, message_id in await pending_deletions():
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramBadRequest as error:
            if "message to delete not found" not in str(error).lower():
                logger.warning("Could not delete daily message (%s)", type(error).__name__)
                continue
        except Exception as error:
            logger.warning("Could not delete daily message (%s)", type(error).__name__)
            continue
        await mark_message_deleted(chat_id, message_id)


async def daily_message_worker(bot):
    zone = ZoneInfo(settings.business_timezone)
    while True:
        try:
            await send_daily_messages(bot, datetime.now(zone))
            await delete_previous_messages(bot)
        except Exception as error:
            logger.warning("Daily message worker failed (%s)", type(error).__name__)
        await asyncio.sleep(60)
