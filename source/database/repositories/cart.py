from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from database import session_maker
from database.models.cart_item import CartItem


async def list_cart_items(telegram_id: int):
    async with session_maker() as session:
        result = await session.scalars(
            select(CartItem)
            .where(CartItem.telegram_id == telegram_id)
            .order_by(CartItem.product_name, CartItem.sku)
        )
        return list(result.all())


async def get_cart_quantities(telegram_id: int):
    async with session_maker() as session:
        result = await session.execute(
            select(CartItem.sku, CartItem.quantity).where(
                CartItem.telegram_id == telegram_id
            )
        )
        return dict(result.all())


async def add_cart_item(
    telegram_id: int,
    sku: str,
    product_name: str,
    unit_price,
):
    statement = sqlite_insert(CartItem).values(
        telegram_id=telegram_id,
        sku=sku,
        product_name=product_name,
        quantity=1,
        unit_price=unit_price,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[CartItem.telegram_id, CartItem.sku],
        set_={
            "product_name": product_name,
            "quantity": CartItem.quantity + 1,
            "unit_price": unit_price,
        },
    )
    async with session_maker() as session:
        await session.execute(statement)
        quantity = await session.scalar(
            select(CartItem.quantity).where(
                CartItem.telegram_id == telegram_id,
                CartItem.sku == sku,
            )
        )
        await session.commit()
        return quantity


async def change_cart_quantity(telegram_id: int, sku: str, change: int):
    if change not in (-1, 1):
        raise ValueError("Изменение количества должно быть +1 или -1")

    async with session_maker() as session:
        item = await session.get(CartItem, (telegram_id, sku))
        if item is None:
            return False
        if change < 0 and item.quantity == 1:
            await session.delete(item)
        else:
            item.quantity += change
        await session.commit()
        return True


async def remove_cart_item(telegram_id: int, sku: str):
    async with session_maker() as session:
        await session.execute(
            delete(CartItem).where(
                CartItem.telegram_id == telegram_id,
                CartItem.sku == sku,
            )
        )
        await session.commit()
