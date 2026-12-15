from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from . import BaseModel


class Order(BaseModel):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    buyer_name: Mapped[str] = mapped_column(String(512), nullable=False)
    buyer_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    buyer_username: Mapped[str | None] = mapped_column(String(64))
    business_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    moysklad_order_id: Mapped[str | None] = mapped_column(String(36))
    moysklad_order_name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
