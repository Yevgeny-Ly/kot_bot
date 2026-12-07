import os, json, base64, asyncio, traceback

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import Update
from aiogram.fsm.storage.memory import MemoryStorage
from aiohttp_socks import ProxyError
from handlers.routers import router
from database.models import BaseModel
from database import engine

BOT_TOKEN = os.getenv("BOT_TOKEN")
TG_API_PROXY = os.getenv("TG_API_PROXY")

dispatcher = Dispatcher(storage=MemoryStorage())
dispatcher.include_router(router)


class RetryMiddleware(BaseRequestMiddleware):
   """Повторяет запрос к Telegram при сетевой ошибке или сбое прокси."""

   async def __call__(self, make_request, bot, method):
      attempts = 3
      for i in range(attempts):
         try:
            return await make_request(bot, method)
         except (TelegramNetworkError, ProxyError, asyncio.TimeoutError):
            if i == attempts - 1:
               raise
            await asyncio.sleep(1)


def make_bot() -> Bot:
   # Новая сессия на каждый вызов: нет устаревших keep-alive соединений
   if TG_API_PROXY:
      session = AiohttpSession(proxy=TG_API_PROXY, timeout=8)
   else:
      session = AiohttpSession(timeout=8)
   session.middleware(RetryMiddleware())
   return Bot(token=BOT_TOKEN, session=session)


async def handler(event, context):
   bot = make_bot()
   try:
      await init_models()

      body = event.get("body")
      if body and event.get("isBase64Encoded"):
         body = base64.b64decode(body).decode("utf-8")
      data = json.loads(body) if body else {}
      update = Update.model_validate(data)

      await dispatcher.feed_update(bot=bot, update=update)
   except Exception:
      traceback.print_exc()   # ошибка попадёт в логи, но Telegram получит 200
   finally:
      await bot.session.close()

   return {"statusCode": 200, "body": ""}


# создается таблица модели в БД (временное решение, потом сменить, т.к. при изменении модели изменения не мигрируют)
# в дальнейшем сделать через миграции "Алембик"
is_db_initialized = False


async def init_models():
   global is_db_initialized

   if not is_db_initialized:
      async with engine.begin() as connection:
         await connection.run_sync(BaseModel.metadata.create_all)
         print("BD initialized")

      is_db_initialized = True
