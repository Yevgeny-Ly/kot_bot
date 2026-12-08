import logging

from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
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
         await message.answer(
            "Вы уже зарегистрированы. Выберите пункт меню:",
            reply_markup=get_reply_keyboard(),
         )
         return

   await message.answer(
      "Для регистрации введите номер телефона без +. Номер будет сохранён.",
      reply_markup=get_reply_keyboard(),
   )
   await state.set_state(Logging_Form.number)


async def _edit_text_safely(message, text, reply_markup=None):
   try:
      await message.edit_text(text=text, reply_markup=reply_markup)
   except TelegramBadRequest as error:
      if "message is not modified" not in str(error).casefold():
         raise

@router.callback_query(F.data == "catalog")
@router.message(F.text == "Каталог")
async def catalog(update: Message | CallbackQuery):
   if isinstance(update, CallbackQuery):
      await update.answer()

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

   if isinstance(update, Message):
      await update.answer(text, reply_markup=reply_markup)
   else:
      if reply_markup is None:
         reply_markup = InlineKeyboardMarkup(inline_keyboard=[])
      await _edit_text_safely(update.message, text, reply_markup)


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
   )

@router.message(Command("cancel"))
async def cancel_processing(message: Message, state: FSMContext):
   await state.clear()
   await message.answer("Регистрация отклонена")

@router.message(Logging_Form.number, F.text)
async def number_processing(message: Message, state: FSMContext):
   phone_number = message.text.strip()
   if not phone_number.isascii() or not phone_number.isdigit():
      await message.answer("Укажите номер телефона без плюса. Используйте только числа")
      return

   if len(phone_number) != 11:
      await message.answer("Номер телефона должен состоять из 11 чисел")
      return

   telegram_user = message.from_user
   if telegram_user is None:
      await message.answer("Не удалось определить ваш Telegram ID. Попробуйте ещё раз через /start")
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
      await message.answer(duplicate_message)
      await state.clear()
      return

   await message.answer(
      f"Регистрация завершена. Номер: {phone_number}. Выберите пункт меню:",
      reply_markup=get_reply_keyboard(),
   )
   await state.clear()

@router.message(F.text == "Правила и условия")
async def terms_and_conditions(message: Message):
   await message.answer(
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
