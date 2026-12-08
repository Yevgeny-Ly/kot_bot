import asyncio
import os

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import inspect

from handlers.routers import router
from database.models import BaseModel
from database import engine
from services.moysklad import warm_catalog_cache


async def init_database():
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
        columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"]
                for column in inspect(sync_conn).get_columns("users")
            }
        )
        if "phone_number" not in columns:
            await conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN phone_number VARCHAR(32)"
            )
        await conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_phone_number "
            "ON users (phone_number)"
        )


async def main():
    await init_database()
    catalog_warm_task = asyncio.create_task(warm_catalog_cache())
    bot = Bot(token=os.environ["BOT_TOKEN"])
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await bot.delete_webhook()
    await dp.start_polling(bot)

asyncio.run(main())
