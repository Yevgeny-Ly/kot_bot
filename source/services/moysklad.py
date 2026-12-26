import asyncio
import logging
import time
from decimal import Decimal, InvalidOperation

from catalog_data import CATEGORIES, category_for_folder_path
from settings import settings
from services.moysklad_client import MoySkladError, get_all_rows, get_rows
from services.pricing import PriceCatalog


_catalog_cache = None
_catalog_cache_at = 0.0
_catalog_lock = asyncio.Lock()
_catalog_refresh_task = None
logger = logging.getLogger(__name__)


def _folder_path(folder):
    parent_path = (folder.get("pathName") or "").strip("/")
    name = (folder.get("name") or "").strip("/")
    return "/".join(part for part in (parent_path, name) if part)


def _stock_value(value):
    try:
        return Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)


def _load_catalog_snapshot():
    prices = PriceCatalog.load(settings.price_data_directory)
    stores = get_all_rows("entity/store")
    store = next(
        (
            item
            for item in stores
            if (item.get("name") or "").strip().casefold()
            == settings.store_name.casefold()
            and not item.get("archived", False)
        ),
        None,
    )
    if store is None:
        raise MoySkladError(f"Склад «{settings.store_name}» не найден")

    folders = get_all_rows("entity/productfolder")
    folder_paths = {
        item["id"]: _folder_path(item)
        for item in folders
        if item.get("id")
    }

    stock_rows = get_rows(
        "report/stock/all/current",
        {
            "stockType": "freeStock",
            "filter": f"storeId={store['id']}",
        },
    )
    stock_by_id = {
        str(item["assortmentId"]): _stock_value(item.get("freeStock"))
        for item in stock_rows
        if item.get("assortmentId")
    }

    assortment = get_all_rows("entity/assortment")

    result = {key: [] for key in CATEGORIES}
    without_price = 0
    assortment_by_sku = {}
    duplicate_skus = set()
    for item in assortment:
        if item.get("archived", False):
            continue
        sku = (item.get("article") or "").strip()
        if not sku:
            continue
        if sku in assortment_by_sku:
            duplicate_skus.add(sku)
            continue
        assortment_by_sku[sku] = item

    for sku in duplicate_skus:
        assortment_by_sku.pop(sku, None)
        logger.warning("Duplicate MoySklad assortment rows for SKU %s", sku)

    for sku, item in assortment_by_sku.items():
        product_folder = item.get("productFolder") or {}
        folder_href = (product_folder.get("meta") or {}).get("href", "")
        folder_id = folder_href.rstrip("/").rsplit("/", 1)[-1]
        path = folder_paths.get(folder_id)
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        free_stock = stock_by_id.get(item_id, Decimal(0))
        egor_stock = Decimal(
            prices.get_egor_stock(sku, settings.egor_external_stock_limit)
        )
        available_stock = free_stock + egor_stock
        if available_stock <= 0:
            continue

        category_key, new_category = category_for_folder_path(path)
        if new_category is not None:
            CATEGORIES.setdefault(category_key, new_category)
        result.setdefault(category_key, [])

        quote = prices.get_quote(sku, moysklad_stock=free_stock)
        if quote is None:
            without_price += 1
            continue

        result[category_key].append(
            {
                "name": " ".join(
                    (item.get("name") or "Без названия").split()
                ),
                "sku": sku,
                "moysklad_meta_href": (item.get("meta") or {}).get("href"),
                "moysklad_meta_type": (item.get("meta") or {}).get("type"),
                "moysklad_store_id": store["id"],
                "price": quote.amount,
                "price_source": quote.source,
                "moysklad_stock": free_stock,
                "egor_stock": egor_stock,
                "available_stock": available_stock,
            }
        )

    if without_price:
        logger.warning(
            "Skipped %s MoySklad products without a safe price", without_price
        )

    for products in result.values():
        products.sort(key=lambda product: product["name"].casefold())
    return result


async def refresh_catalog_cache(*, force=False, allow_stale=True):
    global _catalog_cache, _catalog_cache_at

    if not settings.moysklad_token:
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    async with _catalog_lock:
        now = time.monotonic()
        if (
            not force
            and _catalog_cache is not None
            and now - _catalog_cache_at < settings.catalog_cache_ttl_seconds
        ):
            return _catalog_cache
        try:
            snapshot = await asyncio.to_thread(_load_catalog_snapshot)
        except MoySkladError:
            now = time.monotonic()
            if (
                allow_stale
                and _catalog_cache is not None
                and now - _catalog_cache_at < settings.stale_catalog_cache_ttl_seconds
            ):
                return _catalog_cache
            raise

        _catalog_cache = snapshot
        _catalog_cache_at = time.monotonic()
        return _catalog_cache


def _schedule_catalog_refresh():
    global _catalog_refresh_task

    if _catalog_refresh_task is None or _catalog_refresh_task.done():
        _catalog_refresh_task = asyncio.create_task(refresh_catalog_cache())
        _catalog_refresh_task.add_done_callback(_log_refresh_error)


def _log_refresh_error(task):
    try:
        task.result()
    except MoySkladError as error:
        logger.warning("Background catalog refresh failed (%s)", str(error))
    except Exception as error:
        logger.warning(
            "Background catalog refresh failed (%s)", type(error).__name__
        )


async def warm_catalog_cache():
    """Load the catalog in the background when the bot starts."""
    try:
        await refresh_catalog_cache()
    except MoySkladError as error:
        logger.warning("Initial catalog load failed (%s)", str(error))
    except Exception as error:
        logger.warning(
            "Initial catalog load failed (%s)", type(error).__name__
        )


async def _get_catalog_snapshot():
    if not settings.moysklad_token:
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    now = time.monotonic()
    if _catalog_cache is not None:
        cache_age = now - _catalog_cache_at
        if cache_age < settings.catalog_cache_ttl_seconds:
            return _catalog_cache
        if cache_age < settings.stale_catalog_cache_ttl_seconds:
            _schedule_catalog_refresh()
            return _catalog_cache

    return await refresh_catalog_cache()


async def get_available_categories():
    snapshot = await _get_catalog_snapshot()
    return tuple(
        category_key
        for category_key, products in snapshot.items()
        if products
    )


async def get_category_products(category_key):
    if category_key not in CATEGORIES:
        return []
    snapshot = await _get_catalog_snapshot()
    return list(snapshot.get(category_key, []))


async def get_catalog_products_by_sku():
    snapshot = await _get_catalog_snapshot()
    return {
        product["sku"]: product
        for products in snapshot.values()
        for product in products
    }


async def get_fresh_catalog_products_by_sku():
    """Refresh the stock snapshot without falling back to stale data."""
    snapshot = await refresh_catalog_cache(force=True, allow_stale=False)
    return {
        product["sku"]: product
        for products in snapshot.values()
        for product in products
    }
