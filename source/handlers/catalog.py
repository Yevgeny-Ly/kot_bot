import logging

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from catalog_data import CATEGORIES
from database.repositories.cart import (
    add_cart_item,
    change_cart_quantity,
    get_cart_quantities,
)
from database.repositories.orders import get_pending_reservation_order
from keyboards.catalog import generation_catalog_keyboard, generation_products_keyboard
from services.chat_screens import edit_screen, send_screen
from services.moysklad_client import MoySkladError
from services.moysklad import (
    get_available_categories,
    get_catalog_products_by_sku,
    get_category_products,
)
from services.pricing import format_price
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


@router.callback_query(F.data.startswith("cart:add:"))
async def add_product_to_cart(callback: CallbackQuery):
    if await get_pending_reservation_order(callback.from_user.id) is not None:
        await callback.answer(
            "Оформление уже начато. Повторите кнопку «Оформить заказ».",
            show_alert=True,
        )
        return

    parts = (callback.data or "").split(":")
    category_key = None
    page = 0
    if len(parts) == 5:
        _, _, category_key, page_text, sku = parts
        try:
            page = max(int(page_text), 0)
        except ValueError:
            await callback.answer("Не удалось добавить товар.", show_alert=True)
            return
    elif len(parts) == 3:
        _, _, sku = parts
    else:
        await callback.answer("Не удалось добавить товар.", show_alert=True)
        return

    if category_key is not None and category_key not in CATEGORIES:
        await callback.answer("Категория каталога устарела. Откройте её снова.", show_alert=True)
        return

    try:
        if category_key is None:
            product = (await get_catalog_products_by_sku()).get(sku)
        else:
            products = await get_category_products(category_key)
            product = next((item for item in products if item["sku"] == sku), None)
    except MoySkladError as error:
        logger.error("Catalog load failed (%s)", type(error).__name__)
        await callback.answer("Не удалось проверить товар. Попробуйте позже.", show_alert=True)
        return

    if product is None:
        await callback.answer("Товар больше недоступен в каталоге.", show_alert=True)
        return

    quantity = await add_cart_item(
        callback.from_user.id,
        sku,
        product["name"],
        product["price"],
    )
    await callback.answer(
        f"В корзине {quantity} шт. — {product['name']}"[:200]
    )
    if category_key is not None and callback.message is not None:
        await show_catalog_page(
            callback,
            category_key,
            page,
            answer_callback=False,
        )


@router.callback_query(F.data.startswith("catalog:decrease:"))
async def decrease_catalog_product(callback: CallbackQuery):
    parts = (callback.data or "").split(":")
    if len(parts) != 5:
        await callback.answer("Не удалось изменить количество.", show_alert=True)
        return
    _, _, category_key, page_text, sku = parts
    if not sku or category_key not in CATEGORIES:
        await callback.answer("Каталог устарел. Откройте его снова.", show_alert=True)
        return
    try:
        page = max(int(page_text), 0)
    except ValueError:
        await callback.answer("Не удалось открыть эту страницу.", show_alert=True)
        return
    if await get_pending_reservation_order(callback.from_user.id) is not None:
        await callback.answer(
            "Оформление уже начато. Повторите кнопку «Оформить заказ».",
            show_alert=True,
        )
        return
    changed = await change_cart_quantity(callback.from_user.id, sku, -1)
    if not changed:
        await callback.answer("Этой позиции пока нет в корзине.")
        return
    await callback.answer()
    if callback.message is not None:
        await show_catalog_page(
            callback,
            category_key,
            page,
            answer_callback=False,
        )


@router.callback_query(F.data.startswith("catalog:info:"))
async def catalog_product_info(callback: CallbackQuery):
    sku = (callback.data or "").split(":")[-1]
    try:
        product = (await get_catalog_products_by_sku()).get(sku)
    except MoySkladError as error:
        logger.error("Catalog info lookup failed (%s)", type(error).__name__)
        await callback.answer("Не удалось обновить информацию о товаре.", show_alert=True)
        return
    if product is None:
        await callback.answer("Товар больше недоступен в каталоге.", show_alert=True)
        return
    quantities = await get_cart_quantities(callback.from_user.id)
    quantity = quantities.get(sku, 0)
    await callback.answer(
        f"{product['name']} — {format_price(product['price'])}; в корзине: {quantity} шт."[:200]
    )


async def show_catalog_page(
    callback: CallbackQuery,
    category_key: str,
    page: int,
    *,
    answer_callback: bool = True,
):
    category = CATEGORIES[category_key]
    if answer_callback:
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
    page_size = settings.catalog_products_per_page
    page_count = max((total + page_size - 1) // page_size, 1)
    page = min(page, page_count - 1)
    start = page * page_size
    visible = products[start : start + page_size]
    try:
        cart_quantities = await get_cart_quantities(callback.from_user.id)
    except Exception as error:
        logger.warning("Could not load cart quantities (%s)", type(error).__name__)
        cart_quantities = {}
    if visible:
        product_lines = []
        position = 0
        for item in visible:
            if not item.get("sku"):
                continue
            position += 1
            quantity = cart_quantities.get(item["sku"], 0)
            cart_note = f" · в корзине: {quantity} шт." if quantity else ""
            product_lines.append(
                f"{position}. {item['name']} — {format_price(item['price'])}{cart_note}"
            )
        text = (
            f"📦 {category.title}\n\n"
            + "\n".join(product_lines)
            + "\n\nНажимайте − и + в строке с номером товара."
        )
    else:
        text = f"📦 {category.title}\nВ этой категории сейчас нет товаров в наличии."
    if page_count > 1:
        text += f"\nСтраница {page + 1} из {page_count}."
    await edit_screen(
        callback.message,
        text,
        generation_products_keyboard(
            category_key,
            page,
            total,
            page_size,
            visible,
            cart_quantities,
        ),
        callback.from_user.id,
    )
