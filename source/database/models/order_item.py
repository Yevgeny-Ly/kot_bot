from decimal import Decimal

from sqlalchemy import ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from . import BaseModel


class OrderItem(BaseModel):
    __tablename__ = "order_items"

    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(512), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    moysklad_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    egor_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    moysklad_store_id: Mapped[str | None] = mapped_column(String(36))
    moysklad_meta_href: Mapped[str | None] = mapped_column(String(1024))
    moysklad_meta_type: Mapped[str | None] = mapped_column(String(64))
