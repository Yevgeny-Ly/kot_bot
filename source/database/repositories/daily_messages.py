from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert

from database import session_maker
from database.models.daily_message import DailyMessage
from database.models.user import User


async def pending_recipients(date: str, kind: str) -> list[int]:
    async with session_maker() as session:
        processed = select(DailyMessage.telegram_id).where(
            DailyMessage.date == date, DailyMessage.kind == kind
        )
        return list(await session.scalars(
            select(User.telegram_id)
            .where(User.phone_number.is_not(None), User.telegram_id.not_in(processed))
            .order_by(User.id)
        ))


async def claim_message(date: str, kind: str, telegram_id: int) -> bool:
    async with session_maker() as session:
        result = await session.execute(
            insert(DailyMessage)
            .values(date=date, kind=kind, telegram_id=telegram_id, status="sending")
            .on_conflict_do_nothing()
        )
        await session.commit()
        return result.rowcount == 1


async def finish_message(date: str, kind: str, telegram_id: int, status: str):
    async with session_maker() as session:
        await session.execute(
            update(DailyMessage).where(
                DailyMessage.date == date,
                DailyMessage.kind == kind,
                DailyMessage.telegram_id == telegram_id,
            ).values(status=status)
        )
        await session.commit()


async def release_message(date: str, kind: str, telegram_id: int):
    async with session_maker() as session:
        await session.execute(delete(DailyMessage).where(
            DailyMessage.date == date,
            DailyMessage.kind == kind,
            DailyMessage.telegram_id == telegram_id,
            DailyMessage.status == "sending",
        ))
        await session.commit()
