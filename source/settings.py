import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    bot_token: str
    moysklad_token: str
    database_path: str
    seller_username: str = "x_K_O_T_x_zakaz"
    business_timezone: str = "Europe/Moscow"
    order_start_hour: int = 9
    order_end_hour: int = 18
    store_name: str = "Основной склад"
    products_per_page: int = 20
    catalog_products_per_page: int = 20
    catalog_cache_ttl_seconds: int = 60
    stale_catalog_cache_ttl_seconds: int = 15 * 60
    moysklad_request_timeout_seconds: int = 20
    moysklad_page_size: int = 1000
    price_data_directory: str = ""
    egor_external_stock_limit: int = 10


settings = Settings(
    bot_token=os.getenv("BOT_TOKEN", "").strip(),
    moysklad_token=os.getenv("MOYSKLAD_TOKEN", "").strip(),
    database_path=os.getenv("DB_PATH", "/tmp/kot_opt.db"),
    seller_username=(
        os.getenv("ORDER_SELLER_USERNAME", "x_K_O_T_x_zakaz")
        .strip()
        .lstrip("@")
    ),
    price_data_directory=(
        os.getenv("PRICE_DATA_DIR", "").strip()
        or str(Path(__file__).resolve().parents[1] / "data" / "prices")
    ),
)
