from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from .models.user import User
from .models.bot_screen import BotScreen
from .models.bot_menu import BotMenu
import os

BD_Path = os.getenv("DB_PATH", os.path.join("/tmp", "kot_opt.db"))

engine = create_async_engine(
    url = f"sqlite+aiosqlite:///{BD_Path}"
)

session_maker = async_sessionmaker(engine, expire_on_commit = False)
