from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from database.repositories.users import has_registered_phone, register_user
from forms.user import Logging_Form
from services.chat_screens import get_reply_keyboard, send_screen


router = Router()


@router.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    if message.from_user is not None:
        if await has_registered_phone(message.from_user.id):
            await send_screen(message, "Вы уже зарегистрированы.", get_reply_keyboard())
            return

    await send_screen(
        message,
        "Для регистрации введите номер телефона без +. Номер будет сохранён.",
        get_reply_keyboard(),
    )
    await state.set_state(Logging_Form.number)


@router.message(Command("cancel"))
async def cancel_processing(message: Message, state: FSMContext):
    await state.clear()
    await send_screen(message, "Регистрация отклонена")


@router.message(Command("menu"))
async def restore_menu(message: Message, state: FSMContext):
    if message.chat.type != "private":
        return
    if message.from_user and await has_registered_phone(message.from_user.id):
        await state.clear()
        await send_screen(message, "Главное меню", get_reply_keyboard())
    else:
        await send_screen(message, "Для регистрации нажмите /start")


@router.message(Logging_Form.number, F.text)
async def number_processing(message: Message, state: FSMContext):
    phone_number = message.text.strip()
    if not phone_number.isascii() or not phone_number.isdigit():
        await send_screen(message, "Укажите номер телефона без плюса. Используйте только числа")
        return
    if len(phone_number) != 11:
        await send_screen(message, "Номер телефона должен состоять из 11 чисел")
        return

    user = message.from_user
    if user is None:
        await send_screen(message, "Не удалось определить ваш Telegram ID. Попробуйте ещё раз через /start")
        await state.clear()
        return

    fullname = " ".join(part for part in (user.first_name, user.last_name) if part)
    result = await register_user(user.id, user.username, fullname, phone_number)

    if result:
        text = (
            f"Аккаунт по номеру телефона {phone_number} уже прошёл регистрацию."
            if result == "phone_exists"
            else "Ваш Telegram-аккаунт уже прошёл регистрацию."
        )
        await send_screen(message, text)
        await state.clear()
        return

    await send_screen(message, f"Регистрация завершена. Номер: {phone_number}.", get_reply_keyboard())
    await state.clear()
