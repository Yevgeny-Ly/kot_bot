import unittest
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from catalog_data import CATEGORIES
from database.models import BaseModel
from keyboards.catalog import generation_catalog_keyboard
from services import moysklad


class CatalogTests(unittest.TestCase):
    def test_category_keyboard_uses_central_category_definitions(self):
        markup = generation_catalog_keyboard(("iphone", "redmi"))
        self.assertEqual(markup.inline_keyboard[0][0].text, CATEGORIES["iphone"].title)
        self.assertEqual(markup.inline_keyboard[1][0].callback_data, "category:redmi")

    def test_snapshot_uses_store_stock_and_category_mapping(self):
        stores = [{"id": "store-1", "name": "Основной склад"}]
        folders = [
            {"id": "apple", "pathName": "Смартфоны", "name": "Apple"},
            {"id": "xiaomi", "pathName": "Смартфоны", "name": "Xiaomi"},
        ]
        stock = [
            {"assortmentId": "p1", "freeStock": 2},
            {"assortmentId": "p2", "freeStock": 0},
        ]
        assortment = [
            {
                "id": "p1",
                "name": "iPhone 17",
                "productFolder": {"meta": {"href": "https://example/folder/apple"}},
            },
            {
                "id": "p2",
                "name": "No stock",
                "productFolder": {"meta": {"href": "https://example/folder/xiaomi"}},
            },
        ]
        with patch.object(moysklad, "get_all_rows", side_effect=[stores, folders]), patch.object(
            moysklad, "get_rows", side_effect=[stock, assortment]
        ):
            snapshot = moysklad._load_catalog_snapshot()

        self.assertEqual([item["name"] for item in snapshot["iphone"]], ["iPhone 17"])
        self.assertEqual(snapshot["iphone"][0]["free_stock"], 2)
        self.assertEqual(snapshot["xiaomi"], [])


class RegistrationRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(BaseModel.metadata.create_all)
        self.session_patch = patch(
            "database.repositories.users.session_maker", self.sessions
        )
        self.session_patch.start()

    async def asyncTearDown(self):
        self.session_patch.stop()
        await self.engine.dispose()

    async def test_registration_and_duplicate_cases(self):
        from database.repositories.users import has_registered_phone, register_user

        self.assertIsNone(await register_user(101, "buyer", "Buyer", "89990000001"))
        self.assertTrue(await has_registered_phone(101))
        self.assertEqual(
            await register_user(202, "other", "Other", "89990000001"),
            "phone_exists",
        )
        self.assertEqual(
            await register_user(101, "buyer", "Buyer", "89990000002"),
            "user_exists",
        )


class DatabaseBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_menu_and_screen_rows_are_copied(self):
        from database import bootstrap

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id BIGINT UNIQUE, username VARCHAR, fullname VARCHAR NOT NULL)"
            )
            await connection.exec_driver_sql(
                "INSERT INTO users (telegram_id, username, fullname) VALUES (9, 'legacy', 'Legacy Buyer')"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE bot_screens (chat_id BIGINT, user_id BIGINT, message_id INTEGER, PRIMARY KEY(chat_id, user_id))"
            )
            await connection.exec_driver_sql(
                "CREATE TABLE bot_menus (chat_id BIGINT, user_id BIGINT, message_id INTEGER, PRIMARY KEY(chat_id, user_id))"
            )
            await connection.exec_driver_sql(
                "INSERT INTO bot_screens VALUES (1, 2, 30)"
            )
            await connection.exec_driver_sql("INSERT INTO bot_menus VALUES (1, 2, 20)")

        with patch.object(bootstrap, "engine", engine):
            await bootstrap.initialize_database()
            await bootstrap.initialize_database()

        async with engine.connect() as connection:
            rows = (
                await connection.exec_driver_sql(
                    "SELECT kind, message_id FROM chat_messages ORDER BY kind"
                )
            ).all()
            user_columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in __import__("sqlalchemy").inspect(sync_connection).get_columns("users")
                }
            )
            user_count = (
                await connection.exec_driver_sql("SELECT COUNT(*) FROM users")
            ).scalar_one()
        await engine.dispose()
        self.assertEqual(rows, [("menu", 20), ("screen", 30)])
        self.assertIn("phone_number", user_columns)
        self.assertEqual(user_count, 1)


if __name__ == "__main__":
    unittest.main()
