from sqlalchemy import delete, select

from database import session_maker
from database.models.chat_message import ChatMessage


async def get_message_id(chat_id: int, user_id: int, kind: str):
    async with session_maker() as session:
        record = await session.get(ChatMessage, (chat_id, user_id, kind))
    return record.message_id if record is not None else None


async def save_message_id(chat_id: int, user_id: int, kind: str, message_id: int):
    async with session_maker() as session:
        record = await session.get(ChatMessage, (chat_id, user_id, kind))
        if record is None:
            session.add(
                ChatMessage(
                    chat_id=chat_id,
                    user_id=user_id,
                    kind=kind,
                    message_id=message_id,
                )
            )
        else:
            record.message_id = message_id
        await session.commit()


async def forget_screen(chat_id: int, user_id: int):
    async with session_maker() as session:
        await session.execute(
            delete(ChatMessage).where(
                ChatMessage.chat_id == chat_id,
                ChatMessage.user_id == user_id,
                ChatMessage.kind == "screen",
            )
        )
        await session.commit()


async def list_message_ids_by_kind_prefix(chat_id: int, user_id: int, prefix: str):
    async with session_maker() as session:
        result = await session.scalars(
            select(ChatMessage.message_id).where(
                ChatMessage.chat_id == chat_id,
                ChatMessage.user_id == user_id,
                ChatMessage.kind.startswith(prefix),
            )
        )
        return list(result.all())


async def forget_messages_by_kind_prefix(chat_id: int, user_id: int, prefix: str):
    async with session_maker() as session:
        await session.execute(
            delete(ChatMessage).where(
                ChatMessage.chat_id == chat_id,
                ChatMessage.user_id == user_id,
                ChatMessage.kind.startswith(prefix),
            )
        )
        await session.commit()
