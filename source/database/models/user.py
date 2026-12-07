from . import BaseModel
from sqlalchemy.orm import mapped_column, Mapped
from sqlalchemy import BigInteger

class User(BaseModel):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key = True, autoincrement = True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique = True)
    username: Mapped[str | None]
    fullname: Mapped[str]