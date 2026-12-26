import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from services.daily_messages import current_message, send_daily_messages


class DailyScheduleTests(unittest.IsolatedAsyncioTestCase):
    def test_schedule(self):
        zone = ZoneInfo("Europe/Moscow")
        for hour, minute, expected in (
            (8, 59, None), (9, 0, "morning"), (17, 59, "morning"),
            (18, 0, None), (18, 59, None), (19, 0, "evening"),
        ):
            self.assertEqual(current_message(datetime(2026, 12, 26, hour, minute, tzinfo=zone)), expected)

    async def test_only_claimed_messages_are_sent(self):
        bot = AsyncMock()
        now = datetime(2026, 12, 26, 9, tzinfo=ZoneInfo("Europe/Moscow"))
        with (
            patch("services.daily_messages.pending_recipients", AsyncMock(return_value=[1, 2])),
            patch("services.daily_messages.claim_message", AsyncMock(side_effect=[False, True])),
            patch("services.daily_messages.finish_message", AsyncMock()) as finish,
            patch("services.daily_messages.asyncio.sleep", AsyncMock()),
        ):
            await send_daily_messages(bot, now)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 2)
        finish.assert_awaited_once_with("2026-12-26", "morning", 2, "sent")
