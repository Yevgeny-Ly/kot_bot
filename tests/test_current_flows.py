import unittest
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from catalog_data import CATEGORIES
from database.models import BaseModel
from handlers.cart import _checkout_result_keyboard
from keyboards.catalog import generation_catalog_keyboard
from services import moysklad
from services.pricing import PriceCatalog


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
            {"assortmentId": "p3", "freeStock": 0},
        ]
        assortment = [
            {
                "id": "p1",
                "article": "KOT-0001",
                "name": "iPhone 17",
                "productFolder": {"meta": {"href": "https://example/folder/apple"}},
            },
            {
                "id": "p2",
                "article": "KOT-0002",
                "name": "Xiaomi with Egor stock",
                "productFolder": {"meta": {"href": "https://example/folder/xiaomi"}},
            },
            {
                "id": "p3",
                "article": "KOT-0003",
                "name": "Missing price",
                "productFolder": {"meta": {"href": "https://example/folder/xiaomi"}},
            },
        ]
        prices = PriceCatalog(
            egor_rows=[
                {"sku": "KOT-0001", "market": "rst", "price": "1000", "egor_stock": "3"},
                {"sku": "KOT-0002", "market": "eu", "price": "2000", "egor_stock": "10"},
                {"sku": "KOT-0003", "market": "eu", "price": "", "egor_stock": "5"},
            ],
            etalon_rows=[],
        )
        with (
            patch.object(
                moysklad,
                "get_all_rows",
                side_effect=[stores, folders, assortment],
            ),
            patch.object(moysklad, "get_rows", return_value=stock),
            patch.object(moysklad.PriceCatalog, "load", return_value=prices),
        ):
            snapshot = moysklad._load_catalog_snapshot()

        self.assertEqual([item["name"] for item in snapshot["iphone"]], ["iPhone 17"])
        self.assertEqual(snapshot["iphone"][0]["moysklad_stock"], 2)
        self.assertEqual(snapshot["iphone"][0]["egor_stock"], 3)
        self.assertEqual(snapshot["iphone"][0]["available_stock"], 5)
        self.assertEqual(snapshot["iphone"][0]["price"], Decimal("1000"))
        self.assertEqual([item["name"] for item in snapshot["xiaomi"]], ["Xiaomi with Egor stock"])
        self.assertEqual(snapshot["xiaomi"][0]["moysklad_stock"], 0)
        self.assertEqual(snapshot["xiaomi"][0]["egor_stock"], 10)

    def test_price_priority_and_market_fallback(self):
        prices = PriceCatalog(
            egor_rows=[
                {"sku": "KOT-0001", "market": "rst", "price": "100", "egor_stock": "10"},
                {"sku": "KOT-0002", "market": "rst", "price": "", "egor_stock": "0"},
                {"sku": "KOT-0003", "market": "🇨🇳", "price": "", "egor_stock": "0"},
            ],
            etalon_rows=[
                {"sku": "KOT-0001", "market": "rst", "price": "90"},
                {"sku": "KOT-0002", "market": "eu", "price": "200"},
                {"sku": "KOT-0002", "market": "rst", "price": "300"},
                {"sku": "KOT-0003", "market": "eu", "price": "400"},
            ],
        )

        self.assertEqual(prices.get_quote("KOT-0001").amount, Decimal("100"))
        self.assertEqual(prices.get_quote("KOT-0001").source, "Егор")
        self.assertEqual(prices.get_quote("KOT-0002").amount, Decimal("800"))
        self.assertEqual(prices.get_quote("KOT-0002", moysklad_stock=1).amount, Decimal("300"))
        self.assertEqual(prices.get_quote("KOT-0002").source, "Эталон")
        self.assertEqual(prices.get_quote("KOT-0003").amount, Decimal("900"))


class CheckoutKeyboardTests(unittest.TestCase):
    def test_successful_checkout_hides_cancel_order_button(self):
        markup = _checkout_result_keyboard(order_id="order-123")
        buttons = [button for row in markup.inline_keyboard for button in row]
        self.assertNotIn("Отменить заказ", [button.text for button in buttons])
        self.assertNotIn("order:cancel:order-123", [button.callback_data for button in buttons])

    def test_checkout_error_without_order_id_has_no_cancel_button(self):
        markup = _checkout_result_keyboard(retry=False)
        buttons = [button for row in markup.inline_keyboard for button in row]
        self.assertNotIn("Отменить заказ", [button.text for button in buttons])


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
