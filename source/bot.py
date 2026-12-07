import asyncio, os
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from handlers.routers import router
from database.models import BaseModel
from database import engine

async def main():
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    bot = Bot(token=os.environ["BOT_TOKEN"])
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await bot.delete_webhook()
    await dp.start_polling(bot)

asyncio.run(main())
