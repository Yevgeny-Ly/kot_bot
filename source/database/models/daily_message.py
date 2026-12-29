from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from . import BaseModel


class DailyMessage(BaseModel):
    __tablename__ = "daily_messages"

    date: Mapped[str] = mapped_column(String(10), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    message_id: Mapped[int | None] = mapped_column(nullable=True)
