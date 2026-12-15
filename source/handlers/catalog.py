import logging

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from catalog_data import CATEGORIES
from keyboards.catalog import generation_catalog_keyboard, generation_products_keyboard
from services.chat_screens import edit_screen, send_screen
from services.moysklad_client import MoySkladError
from services.moysklad import get_available_categories, get_category_products
from settings import settings


router = Router()
logger = logging.getLogger(__name__)


@router.callback_query(F.data == "catalog")
@router.message(F.text == "Каталог")
async def catalog(update: Message | CallbackQuery):
    if isinstance(update, CallbackQuery):
        await update.answer()
        target = update.message
        user_id = update.from_user.id
        await edit_screen(target, "Загружаю каталог…", InlineKeyboardMarkup(inline_keyboard=[]), user_id)
    else:
        target = await send_screen(update, "Загружаю каталог…")
        user_id = update.from_user.id if update.from_user is not None else None

    try:
        category_keys = tuple(key for key in await get_available_categories() if key in CATEGORIES)
    except MoySkladError as error:
        logger.error("Catalog load failed (%s)", type(error).__name__)
        text, markup = "Не удалось получить каталог. Попробуйте открыть его позже.", None
    else:
        if category_keys:
            text, markup = "Выберите категорию", generation_catalog_keyboard(category_keys)
        else:
            text, markup = "Сейчас нет товаров в наличии.", None

    if isinstance(update, CallbackQuery) and markup is None:
        markup = InlineKeyboardMarkup(inline_keyboard=[])
    await edit_screen(target, text, markup, user_id)


@router.callback_query(F.data.startswith("category:"))
async def category_info(callback: CallbackQuery):
    key = callback.data.split(":")[-1]
    if key not in CATEGORIES:
        await callback.answer("Эта категория пока не подключена.", show_alert=True)
        return
    await show_catalog_page(callback, key, 0)


@router.callback_query(F.data.startswith("products:"))
async def products_page(callback: CallbackQuery):
    try:
        _, key, page_text = callback.data.split(":", 2)
        page = max(int(page_text), 0)
    except (ValueError, AttributeError):
        await callback.answer("Не удалось открыть эту страницу.", show_alert=True)
        return
    if key not in CATEGORIES:
        await callback.answer("Эта категория пока не подключена.", show_alert=True)
        return
    await show_catalog_page(callback, key, page)


def format_price(value):
    normalized = value.normalize()
    if normalized == normalized.to_integral_value():
        formatted = f"{int(normalized):,}".replace(",", " ")
    else:
        formatted = f"{normalized:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"


async def show_catalog_page(callback: CallbackQuery, category_key: str, page: int):
    category = CATEGORIES[category_key]
    await callback.answer()
    try:
        products = await get_category_products(category_key)
    except MoySkladError as error:
        logger.error("Catalog load failed (%s)", type(error).__name__)
        await edit_screen(
            callback.message,
            "Не удалось получить каталог. Попробуйте открыть категорию позже.",
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅ Назад", callback_data="catalog")]]),
            callback.from_user.id,
        )
        return

    total = len(products)
    page_count = max((total + settings.products_per_page - 1) // settings.products_per_page, 1)
    page = min(page, page_count - 1)
    start = page * settings.products_per_page
    visible = products[start : start + settings.products_per_page]
    if visible:
        lines = [f"• {item['name']} — {format_price(item['price'])}" for item in visible]
        footer = f"\n\nСтраница {page + 1} из {page_count}." if page_count > 1 else ""
        text = f"📦 {category.title}\n\n" + "\n".join(lines) + footer
    else:
        text = f"📦 {category.title}\nВ этой категории сейчас нет товаров в наличии."
    await edit_screen(
        callback.message,
        text,
        generation_products_keyboard(category_key, page, total, settings.products_per_page),
        callback.from_user.id,
    )
