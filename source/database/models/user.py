from . import BaseModel
from sqlalchemy.orm import mapped_column, Mapped
from sqlalchemy import BigInteger, Index, String

class User(BaseModel):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_phone_number", "phone_number", unique = True),)

    id: Mapped[int] = mapped_column(primary_key = True, autoincrement = True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique = True)
    username: Mapped[str | None]
    fullname: Mapped[str]
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable = True)
