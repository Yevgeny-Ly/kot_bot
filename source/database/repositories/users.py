from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database import session_maker
from database.models.user import User


async def has_registered_phone(telegram_id: int) -> bool:
    async with session_maker() as session:
        result = await session.scalar(
            select(User.id).where(
                User.telegram_id == telegram_id,
                User.phone_number.is_not(None),
            )
        )
    return result is not None


async def register_user(telegram_id: int, username: str | None, fullname: str, phone: str):
    async with session_maker() as session:
        phone_owner = await session.scalar(select(User.id).where(User.phone_number == phone))
        user_owner = await session.scalar(select(User.id).where(User.telegram_id == telegram_id))
        if phone_owner is not None:
            return "phone_exists"
        if user_owner is not None:
            return "user_exists"

        session.add(
            User(
                telegram_id=telegram_id,
                username=username,
                fullname=fullname,
                phone_number=phone,
            )
        )
        try:
            await session.commit()
            return None
        except IntegrityError:
            await session.rollback()
            phone_owner = await session.scalar(select(User.id).where(User.phone_number == phone))
            user_owner = await session.scalar(select(User.id).where(User.telegram_id == telegram_id))
            if phone_owner is not None:
                return "phone_exists"
            if user_owner is not None:
                return "user_exists"
            raise
