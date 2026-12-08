import asyncio
import gzip
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation


API_BASE = "https://api.moysklad.ru/api/remap/1.2/"
STORE_NAME = "Основной склад"
CACHE_TTL_SECONDS = 60
STALE_CACHE_TTL_SECONDS = 15 * 60
REQUEST_TIMEOUT_SECONDS = 20
PAGE_SIZE = 1000
ID_BATCH_SIZE = 25

# Xiaomi is direct-only so Redmi products stay in their own category.
CATEGORY_FOLDERS = {
    "iphone": {"paths": ("Смартфоны/Apple",)},
    "xiaomi": {"paths": ("Смартфоны/Xiaomi",)},
    "realme": {"paths": ("Смартфоны/Realme",)},
    "poco": {"paths": ("Смартфоны/Poco",)},
    "redmi": {
        "paths": ("Смартфоны/Xiaomi/Redmi",),
        "include_descendants": True,
    },
    "infinix": {"paths": ("Смартфоны/Infinix",)},
    "pad": {"paths": ("Планшеты",), "include_descendants": True},
    "music_speaker": {
        "paths": ("Портативные колонки",),
        "include_descendants": True,
    },
    "button_telephones": {"paths": ("Кнопки",)},
}


class MoySkladError(Exception):
    """A safe, user-facing MoySklad integration error."""


_catalog_cache = None
_catalog_cache_at = 0.0
_catalog_lock = asyncio.Lock()
_catalog_refresh_task = None
logger = logging.getLogger(__name__)


def _request_json(path, params=None):
    token = os.getenv("MOYSKLAD_TOKEN", "").strip()
    if not token:
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept-Encoding": "gzip",
            "User-Agent": "bot_kot/1.0",
        },
    )

    for attempt in range(3):
        try:
            with urllib.request.urlopen(
                request, timeout=REQUEST_TIMEOUT_SECONDS
            ) as response:
                body = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                return json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code in (429, 500, 502, 503, 504) and attempt < 2:
                retry_after = error.headers.get("Retry-After", "1")
                try:
                    delay = min(max(float(retry_after), 1.0), 5.0)
                except ValueError:
                    delay = 1.0
                time.sleep(delay)
                continue
            raise MoySkladError(f"МойСклад вернул HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            if attempt < 2:
                time.sleep(attempt + 1)
                continue
            raise MoySkladError("Не удалось получить ответ от МойСклад") from None

    raise MoySkladError("Не удалось получить ответ от МойСклад")


def _get_rows(path, params=None):
    data = _request_json(path, params)
    rows = data if isinstance(data, list) else data.get("rows", [])
    return rows if isinstance(rows, list) else []


def _get_all_rows(path):
    rows = []
    offset = 0
    while True:
        page = _get_rows(path, {"limit": PAGE_SIZE, "offset": offset})
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows
        offset += len(page)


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
    stores = _get_all_rows("entity/store")
    store = next(
        (
            item
            for item in stores
            if (item.get("name") or "").strip().casefold()
            == STORE_NAME.casefold()
            and not item.get("archived", False)
        ),
        None,
    )
    if store is None:
        raise MoySkladError(f"Склад «{STORE_NAME}» не найден")

    folders = _get_all_rows("entity/productfolder")
    folder_paths = {
        item["id"]: _folder_path(item)
        for item in folders
        if item.get("id")
    }

    stock_rows = _get_rows(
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
    for start in range(0, len(assortment_ids), ID_BATCH_SIZE):
        id_batch = assortment_ids[start : start + ID_BATCH_SIZE]
        filters = ";".join(f"id={item_id}" for item_id in id_batch)
        assortment.extend(
            _get_rows(
                "entity/assortment",
                {"filter": filters, "limit": PAGE_SIZE},
            )
        )

    result = {key: [] for key in CATEGORY_FOLDERS}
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

        for category_key, settings in CATEGORY_FOLDERS.items():
            include_descendants = settings.get("include_descendants", False)
            matches = any(
                path == target
                or (include_descendants and path.startswith(target + "/"))
                for target in settings["paths"]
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

    if not os.getenv("MOYSKLAD_TOKEN", "").strip():
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    async with _catalog_lock:
        now = time.monotonic()
        if _catalog_cache is not None and now - _catalog_cache_at < CACHE_TTL_SECONDS:
            return _catalog_cache
        try:
            snapshot = await asyncio.to_thread(_load_catalog_snapshot)
        except MoySkladError:
            now = time.monotonic()
            if (
                _catalog_cache is not None
                and now - _catalog_cache_at < STALE_CACHE_TTL_SECONDS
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
    if not os.getenv("MOYSKLAD_TOKEN", "").strip():
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    now = time.monotonic()
    if _catalog_cache is not None:
        cache_age = now - _catalog_cache_at
        if cache_age < CACHE_TTL_SECONDS:
            return _catalog_cache
        if cache_age < STALE_CACHE_TTL_SECONDS:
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
    if category_key not in CATEGORY_FOLDERS:
        return []
    snapshot = await _get_catalog_snapshot()
    return list(snapshot.get(category_key, []))
