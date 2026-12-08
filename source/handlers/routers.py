import logging

from aiogram import Router, F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from forms.user import Logging_Form
from keyboards.catalog import (
   generation_catalog_keyboard,
   generation_products_keyboard,
)
from database.models.bot_screen import BotScreen
from database.models.bot_menu import BotMenu
from database.models.user import User
from database import session_maker
from services.moysklad import (
   MoySkladError,
   get_available_categories,
   get_category_products,
)

router = Router()
logger = logging.getLogger(__name__)
PRODUCTS_PER_PAGE = 10
_last_screen_message_ids = {}

Catalog = {
   "iphone": { "text": "iPhone" },
   "xiaomi": { "text": "Xiaomi" },
   "realme": { "text": "Realme" },
   "poco": { "text": "Poco" },
   "redmi": { "text": "Redmi" },
   "infinix": { "text": "Infinix" },
   "pad": { "text": "Планшеты" },
   "music_speaker": { "text": "Колонки" },
   "button_telephones": { "text": "Кнопочные телефоны" },
}

def get_reply_keyboard():
   keyboard = ReplyKeyboardMarkup(
      keyboard = [
         [KeyboardButton(text = "Каталог"), KeyboardButton(text = "Правила и условия")],
         [KeyboardButton(text = "Контакты")]
      ],
      resize_keyboard = True
   )
   return keyboard


def _screen_key(chat_id: int, user_id: int | None):
   return chat_id, user_id or chat_id


async def _send_screen(message: Message, text: str, reply_markup=None):
   user_id = message.from_user.id if message.from_user is not None else None
   key = _screen_key(message.chat.id, user_id)
   previous_message_id = await _get_last_screen_message_id(key)
   menu_message_id = await _get_menu_message_id(key)
   is_menu_message = isinstance(reply_markup, ReplyKeyboardMarkup)

   # Older versions kept the menu keyboard on the last tracked screen. Keep
   # that message as the menu anchor during the first interaction after update.
   if (
      not is_menu_message
      and menu_message_id is None
      and previous_message_id is not None
   ):
      await _remember_menu_message_id(key, previous_message_id)
      menu_message_id = previous_message_id

   sent_message = await message.answer(text, reply_markup=reply_markup)
   if is_menu_message:
      old_message_ids = {previous_message_id, menu_message_id} - {
         None,
         sent_message.message_id,
      }
      for old_message_id in old_message_ids:
         await _delete_bot_message(message, old_message_id)
      await _remember_menu_message_id(key, sent_message.message_id)
      await _forget_screen_message_id(key)
   else:
      if previous_message_id is not None and previous_message_id != menu_message_id:
         await _delete_bot_message(message, previous_message_id)
      await _remember_screen_message_id(key, sent_message.message_id)
   await _delete_user_message(message)
   return sent_message


async def _delete_bot_message(message: Message, message_id: int):
   try:
      await message.bot.delete_message(message.chat.id, message_id)
   except TelegramAPIError as error:
      logger.debug("Could not delete previous bot message (%s)", type(error).__name__)


async def _delete_user_message(message: Message):
   if message.chat.type != "private":
      return
   try:
      await message.delete()
   except TelegramAPIError as error:
      logger.debug("Could not delete incoming user message (%s)", type(error).__name__)


async def _get_last_screen_message_id(key):
   cached_message_id = _last_screen_message_ids.get(key)
   if cached_message_id is not None:
      return cached_message_id

   try:
      async with session_maker() as session:
         screen = await session.get(BotScreen, key)
   except Exception as error:
      logger.warning("Could not load previous bot screen (%s)", type(error).__name__)
      return None

   if screen is None:
      return None
   _last_screen_message_ids[key] = screen.message_id
   return screen.message_id


async def _remember_screen_message_id(key, message_id):
   chat_id, user_id = key
   try:
      async with session_maker() as session:
         screen = await session.get(BotScreen, key)
         if screen is None:
            session.add(
               BotScreen(
                  chat_id=chat_id,
                  user_id=user_id,
                  message_id=message_id,
               )
            )
         else:
            screen.message_id = message_id
         await session.commit()
   except Exception as error:
      logger.warning("Could not save current bot screen (%s)", type(error).__name__)
   _last_screen_message_ids[key] = message_id


async def _get_menu_message_id(key):
   try:
      async with session_maker() as session:
         menu = await session.get(BotMenu, key)
   except Exception as error:
      logger.warning("Could not load menu message (%s)", type(error).__name__)
      return None

   return menu.message_id if menu is not None else None


async def _remember_menu_message_id(key, message_id):
   chat_id, user_id = key
   try:
      async with session_maker() as session:
         menu = await session.get(BotMenu, key)
         if menu is None:
            session.add(
               BotMenu(chat_id=chat_id, user_id=user_id, message_id=message_id)
            )
         else:
            menu.message_id = message_id
         await session.commit()
   except Exception as error:
      logger.warning("Could not save menu message (%s)", type(error).__name__)


async def _forget_screen_message_id(key):
   chat_id, user_id = key
   try:
      async with session_maker() as session:
         screen = await session.get(BotScreen, key)
         if screen is not None:
            await session.delete(screen)
            await session.commit()
   except Exception as error:
      logger.warning("Could not clear previous bot screen (%s)", type(error).__name__)
   _last_screen_message_ids.pop(key, None)


@router.message(Command("start"))
async def start(message: Message, state: FSMContext):
   await state.clear()

   if message.from_user is not None:
      async with session_maker() as session:
         registered_user = await session.scalar(
            select(User.id).where(
               User.telegram_id == message.from_user.id,
               User.phone_number.is_not(None),
            )
         )

      if registered_user is not None:
         await _send_screen(
            message,
            "Вы уже зарегистрированы.",
            reply_markup=get_reply_keyboard(),
         )
         return

   await _send_screen(
      message,
      "Для регистрации введите номер телефона без +. Номер будет сохранён.",
      reply_markup=get_reply_keyboard(),
   )
   await state.set_state(Logging_Form.number)


async def _edit_text_safely(message, text, reply_markup=None, user_id=None):
   try:
      await message.edit_text(text=text, reply_markup=reply_markup)
   except TelegramBadRequest as error:
      if "message is not modified" not in str(error).casefold():
         raise
   await _remember_screen_message_id(
      _screen_key(message.chat.id, user_id), message.message_id
   )

@router.callback_query(F.data == "catalog")
@router.message(F.text == "Каталог")
async def catalog(update: Message | CallbackQuery):
   if isinstance(update, CallbackQuery):
      await update.answer()
      target_message = update.message
      user_id = update.from_user.id
      await _edit_text_safely(
         target_message,
         "Загружаю каталог…",
         InlineKeyboardMarkup(inline_keyboard=[]),
         user_id=user_id,
      )
   else:
      target_message = await _send_screen(update, "Загружаю каталог…")
      user_id = update.from_user.id if update.from_user is not None else None

   try:
      available_categories = await get_available_categories()
   except MoySkladError as error:
      logger.error("MoySklad catalog request failed (%s)", type(error).__name__)
      text = "Не удалось получить каталог. Попробуйте открыть его позже."
      reply_markup = None
   else:
      available_catalog = {
         key: Catalog[key] for key in available_categories if key in Catalog
      }
      if available_catalog:
         text = "Выберите категорию"
         reply_markup = generation_catalog_keyboard(available_catalog)
      else:
         text = "Сейчас нет товаров в наличии."
         reply_markup = None

   if isinstance(update, CallbackQuery) and reply_markup is None:
      reply_markup = InlineKeyboardMarkup(inline_keyboard=[])
   await _edit_text_safely(target_message, text, reply_markup, user_id=user_id)


@router.callback_query(F.data.startswith("category:"))
async def category_info(callback: CallbackQuery):
   category_key = callback.data.split(":")[-1]
   category = Catalog.get(category_key)
   if category is None:
      await callback.answer("Эта категория пока не подключена.", show_alert=True)
      return

   await _show_catalog_page(callback, category_key, 0)


@router.callback_query(F.data.startswith("products:"))
async def products_page(callback: CallbackQuery):
   try:
      _, category_key, page_text = callback.data.split(":", 2)
      page = max(int(page_text), 0)
   except (ValueError, AttributeError):
      await callback.answer("Не удалось открыть эту страницу.", show_alert=True)
      return

   if category_key not in Catalog:
      await callback.answer("Эта категория пока не подключена.", show_alert=True)
      return

   await _show_catalog_page(callback, category_key, page)


def _format_stock(value):
   stock = value.normalize()
   return format(stock, "f").replace(".", ",")


async def _show_catalog_page(callback: CallbackQuery, category_key: str, page: int):
   category = Catalog[category_key]
   await callback.answer()

   try:
      products = await get_category_products(category_key)
   except MoySkladError as error:
      logger.error("MoySklad catalog request failed (%s)", type(error).__name__)
      text = "Не удалось получить каталог. Попробуйте открыть категорию позже."
      await _edit_text_safely(
         callback.message,
         text=text,
         reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
               [InlineKeyboardButton(text="⬅ Назад", callback_data="catalog")]
            ]
         ),
         user_id=callback.from_user.id,
      )
      return

   total = len(products)
   page_count = max((total + PRODUCTS_PER_PAGE - 1) // PRODUCTS_PER_PAGE, 1)
   page = min(page, page_count - 1)
   start = page * PRODUCTS_PER_PAGE
   visible_products = products[start : start + PRODUCTS_PER_PAGE]

   if visible_products:
      lines = [
         f"• {product['name']} — {_format_stock(product['free_stock'])} шт."
         for product in visible_products
      ]
      pagination = (
         f"\n\nСтраница {page + 1} из {page_count}."
         if page_count > 1
         else ""
      )
      text = (
         f"📦 {category['text']}\n"
         "\n"
         + "\n".join(lines)
         + pagination
      )
   else:
      text = (
         f"📦 {category['text']}\n"
         "В этой категории сейчас нет товаров в наличии."
      )

   await _edit_text_safely(
      callback.message,
      text=text,
      reply_markup=generation_products_keyboard(
         category_key, page, total, PRODUCTS_PER_PAGE
      ),
      user_id=callback.from_user.id,
   )

@router.message(Command("cancel"))
async def cancel_processing(message: Message, state: FSMContext):
   await state.clear()
   await _send_screen(message, "Регистрация отклонена")

@router.message(Logging_Form.number, F.text)
async def number_processing(message: Message, state: FSMContext):
   phone_number = message.text.strip()
   if not phone_number.isascii() or not phone_number.isdigit():
      await _send_screen(
         message,
         "Укажите номер телефона без плюса. Используйте только числа",
      )
      return

   if len(phone_number) != 11:
      await _send_screen(message, "Номер телефона должен состоять из 11 чисел")
      return

   telegram_user = message.from_user
   if telegram_user is None:
      await _send_screen(
         message,
         "Не удалось определить ваш Telegram ID. Попробуйте ещё раз через /start",
      )
      await state.clear()
      return

   fullname = " ".join(
      part for part in (telegram_user.first_name, telegram_user.last_name) if part
   )

   duplicate_message = None
   async with session_maker() as session:
      registered_phone = await session.scalar(
         select(User.id).where(User.phone_number == phone_number)
      )
      registered_user = await session.scalar(
         select(User.id).where(User.telegram_id == telegram_user.id)
      )

      if registered_phone is not None:
         duplicate_message = (
            f"Аккаунт по номеру телефона {phone_number} уже прошёл регистрацию."
         )
      elif registered_user is not None:
         duplicate_message = "Ваш Telegram-аккаунт уже прошёл регистрацию."
      else:
         session.add(
            User(
               telegram_id=telegram_user.id,
               username=telegram_user.username,
               fullname=fullname,
               phone_number=phone_number,
            )
         )
         try:
            await session.commit()
         except IntegrityError:
            await session.rollback()
            registered_phone = await session.scalar(
               select(User.id).where(User.phone_number == phone_number)
            )
            registered_user = await session.scalar(
               select(User.id).where(User.telegram_id == telegram_user.id)
            )
            if registered_phone is not None:
               duplicate_message = (
                  f"Аккаунт по номеру телефона {phone_number} уже прошёл регистрацию."
               )
            elif registered_user is not None:
               duplicate_message = "Ваш Telegram-аккаунт уже прошёл регистрацию."
            else:
               raise

   if duplicate_message is not None:
      await _send_screen(message, duplicate_message)
      await state.clear()
      return

   await _send_screen(
      message,
      f"Регистрация завершена. Номер: {phone_number}.",
      reply_markup=get_reply_keyboard(),
   )
   await state.clear()

@router.message(F.text == "Правила и условия")
async def terms_and_conditions(message: Message):
   await _send_screen(
      message,
      "Можем принимать оплату в USDT 💸 \nКурс и условия согласовываем на момент расчёта."
      "\n🚨Уважаемые клиенты, перед активацией устройств осматривайте их на наличие дефектов."
      "Активированные устройства обмену или возврату подлежат в следующих случаях:"
      "\n- устройство не включается (не актив)"
      "\n- не активируется, заблокирован оператором"
      "\n- проблема с экраном (не актив или после активации проблема обнаружена в день активации)"
      "\n- проблема с камерой(проблема обнаружена в день активации)"
      "\n- нет сети (не видит SIM)"
      "\n- проблема с динамиком (проблема обнаружена в день активации)"
      "\n- проблема с боковыми кнопками (проблема обнаружена в день активации)"
      "\nГарантия действует в течении установленных сроков обслуживания - 7 дней с момента отгрузки."
   )


@router.message()
async def delete_unhandled_message(message: Message):
   await _delete_user_message(message)
