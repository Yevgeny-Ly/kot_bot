from sqlalchemy import BigInteger, Integer
from sqlalchemy.orm import Mapped, mapped_column

from . import BaseModel


class BotMenu(BaseModel):
    __tablename__ = "bot_menus"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(Integer, nullable=False)
