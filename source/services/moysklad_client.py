import gzip
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from settings import settings


API_BASE = "https://api.moysklad.ru/api/remap/1.2/"


class MoySkladError(Exception):
    """Safe integration error without credentials or raw response bodies."""


def request_json(path, params=None):
    if not settings.moysklad_token:
        raise MoySkladError("Не задан MOYSKLAD_TOKEN")

    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {settings.moysklad_token}",
            "Accept-Encoding": "gzip",
            "User-Agent": "bot_kot/1.0",
        },
    )

    for attempt in range(3):
        try:
            with urllib.request.urlopen(
                request, timeout=settings.moysklad_request_timeout_seconds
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


def get_rows(path, params=None):
    data = request_json(path, params)
    rows = data if isinstance(data, list) else data.get("rows", [])
    return rows if isinstance(rows, list) else []


def get_all_rows(path):
    rows = []
    offset = 0
    while True:
        page = get_rows(path, {"limit": settings.moysklad_page_size, "offset": offset})
        rows.extend(page)
        if len(page) < settings.moysklad_page_size:
            return rows
        offset += len(page)
