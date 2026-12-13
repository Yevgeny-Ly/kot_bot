import asyncio
from contextlib import suppress
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from handlers.routers import router
from database import engine
from database.bootstrap import initialize_database
from services.moysklad import warm_catalog_cache
from settings import settings


async def main():
    if not settings.bot_token:
        raise RuntimeError("Не задан BOT_TOKEN")

    await initialize_database()
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    catalog_warm_task = asyncio.create_task(warm_catalog_cache())
    try:
        await bot.delete_webhook()
        await dp.start_polling(bot)
    finally:
        catalog_warm_task.cancel()
        with suppress(asyncio.CancelledError):
            await catalog_warm_task
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
