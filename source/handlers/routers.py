from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from forms.user import Logging_Form
from keyboards.catalog import generation_catalog_keyboard
from database.models.user import User
from database import session_maker

router = Router()

Catalog = {
   "special_offers" : { "text" : "Специальное предлложение", "description" : "Знойные скидки" },
   "iphone" : { "text" : "iPhone", "description" : "Яблоки" },
   "xiaomi" : { "text" : "Xiaomi", "description" : "Сяоми" },
   "realme" : { "text" : "Realme", "description" : "Рил Ми" },
   "poco" : { "text" : "Poco", "description" : "Покофоны" },
   "redmi" : { "text" : "Redmi", "description" : "Рэдми" },
   "infinix" : { "text" : "Infinix", "description" : "Инфиникс" },
   "pad" : { "text" : "Планшеты", "description" : "Планшеты" },
   "music_speaker": { "text": "Колонки", "description" : "Качественные колонки" },
   "cameras": { "text": "Фотоаппараты", "description" : "Запечатли события" },
   "button_telephones": { "text": "Кнопочные телефоны", "description" : "Возвращают в прошлое" }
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
   await message.answer(
      "Для регистрации пожалуйста введите номер телефона без +"
   )
   await state.set_state(Logging_Form.number)

@router.callback_query(F.data == "catalog")
@router.message(F.text == "Каталог")
async def catalog(update: Message | CallbackQuery):
   if isinstance(update, Message):
      await update.answer(
         "Выберите категорию",
         reply_markup=generation_catalog_keyboard(Catalog)
      )
   else:
      await update.message.edit_text(
         "Выберите категорию",
         reply_markup=generation_catalog_keyboard(Catalog)
      )


@router.callback_query(F.data.startswith("category:"))
async def category_info(callback: CallbackQuery):
   category_key = callback.data.split(":")[-1]
   category = Catalog.get(category_key)

   await callback.message.edit_text(
      text = category["description"],
      reply_markup = InlineKeyboardMarkup(
        inline_keyboard = [
           [
              InlineKeyboardButton(
                 text = "⬅ Назад",
                 callback_data = "catalog"
              )
           ]
        ]
      )
   )

@router.message(Command("cancel"))
async def cancel_processing(message: Message, state: FSMContext):
   await state.clear()
   await message.answer("Регистрация отклонена")

@router.message(Logging_Form.number, F.text)
async def number_processing(message: Message, state: FSMContext):
   if not message.text.isdigit():
      await message.answer("Укажите номер телефона без плюса. Используйте только числа")
      return

   if len(message.text) != 11:
      await message.answer("Номер телефона должен состоять из 11 чисел")
      return

   await state.update_data(number = int(message.text))

   data = await state.get_data()
   number = data["number"]

   await message.answer(
      f"Успешно прошли регистрацию, на номер: \n {number}",
      reply_markup = get_reply_keyboard()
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
