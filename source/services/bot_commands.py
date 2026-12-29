import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand


logger = logging.getLogger(__name__)


async def configure_bot_commands(bot):
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="menu", description="Восстановить кнопки меню"),
        ])
    except TelegramAPIError as error:
        logger.warning("Could not configure bot commands (%s)", type(error).__name__)
