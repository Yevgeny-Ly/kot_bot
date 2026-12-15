from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from settings import settings
from .models.user import User
from .models.chat_message import ChatMessage
from .models.cart_item import CartItem
from .models.order import Order
from .models.order_item import OrderItem
from .models.order_notification import OrderNotification
engine = create_async_engine(
    url=f"sqlite+aiosqlite:///{settings.database_path}"
)

session_maker = async_sessionmaker(engine, expire_on_commit = False)
