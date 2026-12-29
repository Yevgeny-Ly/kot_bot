import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from services.daily_messages import current_message, send_daily_messages
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from database.models import BaseModel
from database.repositories import daily_messages as repository


class DailyScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_messages_are_queued_and_new_one_kept(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(BaseModel.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            with patch.object(repository, "session_maker", sessions):
                await repository.claim_message("2026-12-26", "morning", 1)
                await repository.finish_message("2026-12-26", "morning", 1, "sent", 101)
                await repository.claim_message("2026-12-26", "evening", 1)
                await repository.finish_message("2026-12-26", "evening", 1, "sent", 102)
                self.assertEqual(await repository.pending_deletions(), [(1, 101)])
                await repository.mark_message_deleted(1, 101)
                self.assertEqual(await repository.pending_deletions(), [])
                self.assertFalse(await repository.claim_message("2026-12-26", "morning", 1))
        finally:
            await engine.dispose()

    def test_schedule(self):
        zone = ZoneInfo("Europe/Moscow")
        for hour, minute, expected in (
            (8, 59, None), (9, 0, "morning"), (17, 59, "morning"),
            (18, 0, None), (18, 59, None), (19, 0, "evening"),
        ):
            self.assertEqual(current_message(datetime(2026, 12, 26, hour, minute, tzinfo=zone)), expected)

    async def test_only_claimed_messages_are_sent(self):
        bot = AsyncMock()
        bot.send_message.return_value.message_id = 123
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
        finish.assert_awaited_once_with("2026-12-26", "morning", 2, "sent", 123)
