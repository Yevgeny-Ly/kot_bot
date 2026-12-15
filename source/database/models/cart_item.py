from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from . import BaseModel


class CartItem(BaseModel):
    __tablename__ = "cart_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_cart_items_positive_quantity"),
    )

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(512), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
