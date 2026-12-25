import logging

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from database.repositories.chat_messages import (
    forget_messages_by_kind_prefix,
    forget_screen,
    get_message_id,
    list_message_ids_by_kind_prefix,
    save_message_id,
)


logger = logging.getLogger(__name__)
_last_screen_message_ids = {}


def get_reply_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Каталог"), KeyboardButton(text="Корзина")],
            [KeyboardButton(text="Правила и условия"), KeyboardButton(text="Контакты")],
            [KeyboardButton(text="Доставка по городам")],
        ],
        resize_keyboard=True,
    )


def screen_key(chat_id: int, user_id: int | None):
    return chat_id, user_id or chat_id


async def delete_user_message(message: Message):
    if message.chat.type != "private":
        return
    try:
        await message.delete()
    except TelegramAPIError as error:
        logger.debug("Could not delete incoming user message (%s)", type(error).__name__)


async def _get_message_id(key, kind):
    if kind == "screen" and key in _last_screen_message_ids:
        return _last_screen_message_ids[key]
    try:
        message_id = await get_message_id(*key, kind)
    except Exception as error:
        logger.warning("Could not load tracked chat message (%s)", type(error).__name__)
        return None
    return message_id


async def _remember_message(key, kind, message_id):
    try:
        await save_message_id(*key, kind, message_id)
    except Exception as error:
        logger.warning("Could not save tracked chat message (%s)", type(error).__name__)
    if kind == "screen":
        _last_screen_message_ids[key] = message_id


async def _forget_screen(key):
    try:
        await forget_screen(*key)
    except Exception as error:
        logger.warning("Could not clear previous bot screen (%s)", type(error).__name__)
    _last_screen_message_ids.pop(key, None)


async def _delete_message(message: Message, message_id: int):
    try:
        await message.bot.delete_message(message.chat.id, message_id)
    except TelegramAPIError as error:
        logger.debug("Could not delete previous bot message (%s)", type(error).__name__)


async def delete_tracked_messages_by_kind_prefix(bot, chat_id: int, user_id: int, prefix: str):
    message_ids = await list_message_ids_by_kind_prefix(chat_id, user_id, prefix)
    for message_id in message_ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError as error:
            logger.debug("Could not delete tracked bot message (%s)", type(error).__name__)
    await forget_messages_by_kind_prefix(chat_id, user_id, prefix)


async def send_screen(message: Message, text: str, reply_markup=None):
    user_id = message.from_user.id if message.from_user is not None else None
    key = screen_key(message.chat.id, user_id)
    if user_id is not None:
        await delete_tracked_messages_by_kind_prefix(
            message.bot, message.chat.id, user_id, "cart_"
        )
    previous_screen_id = await _get_message_id(key, "screen")
    menu_id = await _get_message_id(key, "menu")
    is_menu = isinstance(reply_markup, ReplyKeyboardMarkup)

    if not is_menu and menu_id is None and previous_screen_id is not None:
        await _remember_message(key, "menu", previous_screen_id)
        menu_id = previous_screen_id

    sent = await message.answer(text, reply_markup=reply_markup)
    if is_menu:
        for old_id in {previous_screen_id, menu_id} - {None, sent.message_id}:
            await _delete_message(message, old_id)
        await _remember_message(key, "menu", sent.message_id)
        await _forget_screen(key)
    else:
        if previous_screen_id is not None and previous_screen_id != menu_id:
            await _delete_message(message, previous_screen_id)
        await _remember_message(key, "screen", sent.message_id)

    await delete_user_message(message)
    return sent


async def edit_screen(message, text, reply_markup=None, user_id=None):
    try:
        await message.edit_text(text=text, reply_markup=reply_markup)
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error).casefold():
            raise
    await _remember_message(
        screen_key(message.chat.id, user_id), "screen", message.message_id
    )
