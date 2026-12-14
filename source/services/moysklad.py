import asyncio
import logging
import time
from decimal import Decimal, InvalidOperation

from catalog_data import CATEGORIES
from settings import settings
from services.moysklad_client import MoySkladError, get_all_rows, get_rows


PAGE_SIZE = settings.moysklad_page_size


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

    assortment = []
    assortment_ids = list(stock_by_id)
    for start in range(0, len(assortment_ids), settings.moysklad_id_batch_size):
        id_batch = assortment_ids[start : start + settings.moysklad_id_batch_size]
        filters = ";".join(f"id={item_id}" for item_id in id_batch)
        assortment.extend(
            get_rows(
                "entity/assortment",
                {"filter": filters, "limit": PAGE_SIZE},
            )
        )

    result = {key: [] for key in CATEGORIES}
    for item in assortment:
        if item.get("archived", False):
            continue

        product_folder = item.get("productFolder") or {}
        folder_href = (product_folder.get("meta") or {}).get("href", "")
        folder_id = folder_href.rstrip("/").rsplit("/", 1)[-1]
        path = folder_paths.get(folder_id)
        item_id = str(item.get("id") or "")
        if not path or not item_id:
            continue
        free_stock = stock_by_id.get(item_id, Decimal(0))
        if free_stock <= 0:
            continue

        for category_key, category in CATEGORIES.items():
            matches = any(
                path == target
                or (
                    category.include_descendants
                    and path.startswith(target + "/")
                )
                for target in category.folder_paths
            )
            if matches:
                result[category_key].append(
                    {
                        "name": " ".join(
                            (item.get("name") or "Без названия").split()
                        ),
                        "free_stock": free_stock,
                    }
                )
                break

    for products in result.values():
        products.sort(key=lambda product: product["name"].casefold())
    return result


async def refresh_catalog_cache():
    global _catalog_cache, _catalog_cache_at

    if not settings.moysklad_token:
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    async with _catalog_lock:
        now = time.monotonic()
        if (
            _catalog_cache is not None
            and now - _catalog_cache_at < settings.catalog_cache_ttl_seconds
        ):
            return _catalog_cache
        try:
            snapshot = await asyncio.to_thread(_load_catalog_snapshot)
        except MoySkladError:
            now = time.monotonic()
            if (
                _catalog_cache is not None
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
        logger.warning("Background MoySklad catalog refresh failed (%s)", str(error))
    except Exception as error:
        logger.warning(
            "Background MoySklad catalog refresh failed (%s)", type(error).__name__
        )


async def warm_catalog_cache():
    """Load the catalog in the background when the bot starts."""
    try:
        await refresh_catalog_cache()
    except MoySkladError as error:
        logger.warning("Initial MoySklad catalog load failed (%s)", str(error))
    except Exception as error:
        logger.warning(
            "Initial MoySklad catalog load failed (%s)", type(error).__name__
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
