import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from services.bot_commands import configure_bot_commands


class BotCommandsTests(unittest.IsolatedAsyncioTestCase):
    async def test_registers_menu_commands(self):
        bot = AsyncMock()
        await configure_bot_commands(bot)
        commands = bot.set_my_commands.await_args.args[0]
        self.assertEqual([command.command for command in commands], ["start", "menu"])
