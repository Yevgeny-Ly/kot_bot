import asyncio
from contextlib import suppress
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from handlers.routers import router
from database import engine
from database.bootstrap import initialize_database
from services.moysklad import warm_catalog_cache
from services.order_notifications import order_notification_worker
from services.daily_messages import daily_message_worker
from services.bot_commands import configure_bot_commands
from settings import settings


async def main():
    if not settings.bot_token:
        raise RuntimeError("Не задан BOT_TOKEN")

    await initialize_database()
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    catalog_warm_task = asyncio.create_task(warm_catalog_cache())
    order_notification_task = asyncio.create_task(order_notification_worker(bot))
    daily_message_task = asyncio.create_task(daily_message_worker(bot))
    try:
        await bot.delete_webhook()
        await configure_bot_commands(bot)
        await dp.start_polling(bot)
    finally:
        for task in (catalog_warm_task, order_notification_task, daily_message_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
