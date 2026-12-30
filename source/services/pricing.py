import csv
import logging
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from services.moysklad_client import MoySkladError


logger = logging.getLogger(__name__)
ETALON_ONLY_SURCHARGE = Decimal("500")
EGOR_SURCHARGE = Decimal("250")


class PriceDataError(MoySkladError):
    """Supplier price data is unavailable or has an invalid structure."""


@dataclass(frozen=True)
class PriceQuote:
    amount: Decimal
    source: str


def _read_rows(path: Path, required=None):
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            required = required or {"sku", "market", "price"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise PriceDataError(
                    f"В файле {path.name} отсутствуют обязательные колонки"
                )
            return list(reader)
    except OSError:
        raise PriceDataError(f"Не удалось прочитать файл {path.name}") from None


def _parse_price(value, filename, row_number):
    text = (value or "").strip().replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        price = Decimal(text)
    except InvalidOperation:
        raise PriceDataError(
            f"В файле {filename} некорректная цена в строке {row_number}"
        ) from None
    if not price.is_finite() or price <= 0:
        raise PriceDataError(
            f"В файле {filename} некорректная цена в строке {row_number}"
        )
    return price


def _parse_stock(value, row_number):
    text = (value or "").strip().replace(" ", "").replace(",", ".")
    if not text:
        return 0
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise PriceDataError(
            f"В файле egor.csv некорректный остаток в строке {row_number}"
        ) from None
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise PriceDataError(
            f"В файле egor.csv некорректный остаток в строке {row_number}"
        )
    return int(amount)


def _market(value, *, source):
    text = (value or "").strip().casefold().replace(" ", "")
    if source == "egor":
        return "rst" if "🇷🇺" in text or "рст" in text or text == "rst" else "eu"
    if text in {"both", "eu/rst", "rst/eu", "eu+rst", "rst+eu"}:
        return "both"
    if text == "rst":
        return "rst"
    if text == "eu":
        return "eu"
    if text == "kz":
        return "kz"
    if "kz" in text or "каз" in text:
        return "kz"
    has_rst = "рст" in text or "ростест" in text
    has_eu = "eu" in text or "евро" in text
    if has_rst and has_eu:
        return "both"
    if has_rst:
        return "rst"
    if has_eu:
        return "eu"
    return "unknown"


class PriceCatalog:
    """Resolves prices in priority order: Egor, Etalon, then manual fallback."""

    def __init__(self, egor_rows, etalon_rows, manual_rows=()):
        self._egor_by_sku = defaultdict(list)
        self._egor_skus = set()
        self._egor_stock_by_sku = defaultdict(set)
        self._market_by_sku = defaultdict(set)
        self._etalon_by_sku_market = defaultdict(list)
        self._manual_by_sku_market = defaultdict(list)
        self._manual_markets_by_sku = defaultdict(set)
        self._conflicted_egor = set()

        for row in egor_rows:
            sku = (row.get("sku") or "").strip()
            if not sku:
                continue
            self._egor_skus.add(sku)
            market = _market(row.get("market"), source="egor")
            self._market_by_sku[sku].add(market)
            egor_stock = _parse_stock(row.get("egor_stock"), row.get("_row", "?"))
            self._egor_stock_by_sku[sku].add(egor_stock)
            price = _parse_price(row.get("price"), "egor.csv", row.get("_row", "?"))
            if price is not None:
                self._egor_by_sku[sku].append(price)

        for row in etalon_rows:
            sku = (row.get("sku") or "").strip()
            if not sku:
                continue
            market = _market(row.get("market"), source="etalon")
            price = _parse_price(
                row.get("price"), "etalon.csv", row.get("_row", "?")
            )
            match_type = (row.get("match_type") or "exact").strip().casefold()
            if match_type not in {"exact", "alternate_color"}:
                match_type = "exact"
            if price is not None and market not in ("unknown", "kz"):
                self._etalon_by_sku_market[(sku, market, match_type)].append(price)

        for index, row in enumerate(manual_rows, start=2):
            sku = (row.get("sku") or "").strip()
            if not sku:
                continue
            market = _market(row.get("market"), source="manual")
            if market not in {"eu", "rst", "both"}:
                raise PriceDataError(
                    f"В файле manual_prices.csv некорректный регион в строке {index}"
                )
            price = _parse_price(
                row.get("price"), "manual_prices.csv", row.get("_row", index)
            )
            if price is not None:
                self._manual_by_sku_market[(sku, market)].append(price)
                self._manual_markets_by_sku[sku].add(market)

        for sku, prices in self._egor_by_sku.items():
            if len(set(prices)) > 1:
                self._conflicted_egor.add(sku)
                logger.warning("Conflicting Egor prices for SKU %s", sku)

        for sku, stocks in self._egor_stock_by_sku.items():
            if len(stocks) > 1:
                logger.warning("Conflicting Egor stock values for SKU %s", sku)

    @classmethod
    def load(cls, directory):
        directory = Path(directory)
        egor_path = directory / "egor.csv"
        etalon_path = directory / "etalon.csv"
        missing = [path.name for path in (egor_path, etalon_path) if not path.is_file()]
        if missing:
            raise PriceDataError("Не найдены файлы цен: " + ", ".join(missing))

        egor_rows = _read_rows(
            egor_path,
            {"sku", "market", "price", "egor_stock"},
        )
        etalon_rows = _read_rows(etalon_path)
        manual_path = directory / "manual_prices.csv"
        manual_rows = (
            _read_rows(manual_path)
            if manual_path.is_file()
            else []
        )
        for index, row in enumerate(egor_rows, start=2):
            row["_row"] = index
        for index, row in enumerate(etalon_rows, start=2):
            row["_row"] = index
        for index, row in enumerate(manual_rows, start=2):
            row["_row"] = index
        return cls(egor_rows, etalon_rows, manual_rows)

    @staticmethod
    def _single_price(prices):
        unique = set(prices)
        if len(unique) != 1:
            return None
        return next(iter(unique))

    @property
    def egor_skus(self):
        return frozenset(self._egor_skus)

    def get_egor_stock(self, sku, limit):
        sku = (sku or "").strip()
        amounts = self._egor_stock_by_sku.get(sku, set())
        if len(amounts) != 1:
            return 0
        return min(next(iter(amounts)), max(limit, 0))

    def get_quote(self, sku, *, moysklad_stock=0):
        sku = (sku or "").strip()
        if not sku or sku in self._conflicted_egor:
            return None

        egor_price = self._single_price(self._egor_by_sku.get(sku, []))
        if egor_price is not None:
            return PriceQuote(egor_price + EGOR_SURCHARGE, "Егор")

        markets = self._market_by_sku.get(sku, set())
        if len(markets) > 1:
            return None
        if markets:
            target_market = next(iter(markets))
        else:
            manual_markets = self._manual_markets_by_sku.get(sku, set())
            if len(manual_markets) > 1:
                return None
            etalon_markets = {
                market
                for item_sku, market, _ in self._etalon_by_sku_market
                if item_sku == sku and market in {"eu", "rst"}
            }
            if not manual_markets and len(etalon_markets) > 1:
                return None
            target_market = next(iter(manual_markets or etalon_markets), "eu")
        for market in (target_market, "both"):
            for match_type in ("exact", "alternate_color"):
                prices = self._etalon_by_sku_market.get(
                    (sku, market, match_type), []
                )
                if prices:
                    amount = self._single_price(prices)
                    if amount is not None:
                        surcharge = (
                            ETALON_ONLY_SURCHARGE
                            if moysklad_stock <= 0
                            else Decimal("0")
                        )
                        return PriceQuote(amount + surcharge, "Эталон")
        for market in (target_market, "both"):
            prices = self._manual_by_sku_market.get((sku, market), [])
            if prices:
                amount = self._single_price(prices)
                return (
                    PriceQuote(amount, "Ручная цена")
                    if amount is not None
                    else None
                )
        return None


def format_price(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral_value():
        formatted = f"{int(normalized):,}".replace(",", " ")
    else:
        formatted = f"{normalized:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"
