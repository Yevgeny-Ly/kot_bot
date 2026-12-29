"""Build daily bot price CSV files from Egor text and an Etalon XLSX price list.

This utility uses only the Python standard library. It never guesses a SKU:
unmatched or ambiguous products are written to review.csv and excluded from
the published snapshot.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import posixpath
import re
import shutil
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from product_matching_rules import (
    alternate_match,
    default_market,
    expand_station_colors,
    matching_key,
    normalize_name,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRICE_DIRECTORY = PROJECT_ROOT / "data" / "prices"
DEFAULT_MAPPING = PRICE_DIRECTORY / "sku_mapping.xlsx"
DEFAULT_PREVIEW_ROOT = PRICE_DIRECTORY / "preview"
DEFAULT_EGOR_STOCK = 10
BUSINESS_TIMEZONE = ZoneInfo("Europe/Moscow")

XLSX_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "package_rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}

PRICE_LINE = re.compile(
    r"^(?P<name>.+?)\s+[-–—]\s+"
    r"(?P<price>\d[\d\s\u00a0\u202f.,]*)\s*"
    r"(?:₽|руб(?:\.|лей)?)?\s*$",
    re.IGNORECASE,
)
CYRILLIC_LOOKALIKE = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "х": "x",
        "у": "y",
        "к": "k",
        "м": "m",
        "т": "t",
        "н": "h",
        "в": "b",
    }
)
REVIEW_FIELDS = (
    "Источник",
    "Строка",
    "Позиция",
    "Регион",
    "Цена",
    "SKU",
    "Статус",
    "Комментарий",
    "Кандидаты из таблицы SKU",
    "Блокирует публикацию",
)


class ImportErrorMessage(Exception):
    """An expected input or data validation error for the command line."""


@dataclass(frozen=True)
class SheetRow:
    number: int
    cells: dict[str, str]


@dataclass(frozen=True)
class ProductMapping:
    sku: str
    name: str
    market: str
    identifier: str = ""
    match_type: str = "exact"


@dataclass(frozen=True)
class PriceRow:
    sku: str
    market: str
    price: Decimal
    name: str
    source_id: str = ""
    match_type: str = "exact"


@dataclass
class ReviewRow:
    source: str
    row: str
    name: str
    market: str = ""
    price: str = ""
    sku: str = ""
    status: str = ""
    detail: str = ""
    candidates: str = ""
    blocking: bool = False


def _cell_column(reference: str) -> str:
    return "".join(character for character in reference if character.isalpha())


def _read_xlsx(path: Path) -> dict[str, list[SheetRow]]:
    if not path.is_file():
        raise ImportErrorMessage(f"Не найден XLSX-файл: {path}")
    try:
        with zipfile.ZipFile(path) as workbook:
            workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
            relationships_xml = ET.fromstring(
                workbook.read("xl/_rels/workbook.xml.rels")
            )
            relationships = {
                relationship.attrib["Id"]: relationship.attrib["Target"]
                for relationship in relationships_xml.findall(
                    "package_rel:Relationship", XLSX_NS
                )
            }
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in workbook.namelist():
                shared_root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
                shared_strings = [
                    "".join(text.text or "" for text in item.findall(".//main:t", XLSX_NS))
                    for item in shared_root.findall("main:si", XLSX_NS)
                ]

            sheets: dict[str, list[SheetRow]] = {}
            for sheet in workbook_xml.findall("main:sheets/main:sheet", XLSX_NS):
                relationship_id = sheet.attrib[f"{{{XLSX_NS['rel']}}}id"]
                target = relationships.get(relationship_id)
                if not target:
                    continue
                if target.startswith("/"):
                    sheet_path = target.lstrip("/")
                else:
                    sheet_path = posixpath.normpath(posixpath.join("xl", target))
                root = ET.fromstring(workbook.read(sheet_path))
                parsed_rows: list[SheetRow] = []
                sheet_data = root.find("main:sheetData", XLSX_NS)
                if sheet_data is None:
                    sheets[sheet.attrib["name"]] = parsed_rows
                    continue
                for row in sheet_data.findall("main:row", XLSX_NS):
                    cells: dict[str, str] = {}
                    for cell in row.findall("main:c", XLSX_NS):
                        column = _cell_column(cell.attrib.get("r", ""))
                        if not column:
                            continue
                        value = cell.find("main:v", XLSX_NS)
                        text = value.text if value is not None and value.text else ""
                        if cell.attrib.get("t") == "s" and text:
                            text = shared_strings[int(text)]
                        elif cell.attrib.get("t") == "inlineStr":
                            text = "".join(
                                item.text or ""
                                for item in cell.findall(".//main:t", XLSX_NS)
                            )
                        cells[column] = text.strip()
                    parsed_rows.append(SheetRow(int(row.attrib["r"]), cells))
                sheets[sheet.attrib["name"]] = parsed_rows
            return sheets
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError) as error:
        raise ImportErrorMessage(
            f"Не удалось прочитать XLSX-файл {path.name}: {error}"
        ) from None


def normalize_header(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[a-zа-я0-9]+", value))


def _market_from_egor(value: str) -> str:
    # Project rule: Russia is RST; every other or absent flag is EU.
    return "rst" if "🇷🇺" in value or "рст" in value.casefold() else "eu"


def _market_from_etalon(value: str) -> str:
    if "🇷🇺" in value:
        return "rst"
    if "🇪🇺" in value:
        return "eu"
    text = normalize_header(value).replace(" ", "")
    has_eu = "eu" in text or "евро" in text
    has_rst = "рст" in text or "ростест" in text
    has_kz = "kz" in text or "каз" in text
    if has_kz and (has_eu or has_rst):
        return "unknown"
    if has_kz:
        return "kz"
    if has_eu and has_rst:
        return "both"
    if has_eu:
        return "eu"
    if has_rst:
        return "rst"
    return "unknown"


def _parse_price(value: str) -> Decimal | None:
    text = (value or "").strip().replace("\u00a0", "").replace("\u202f", "")
    text = text.replace(" ", "").replace("₽", "").replace("руб.", "")
    if not text or text in {"-", "—", "–"}:
        return None
    if "," in text and "." in text:
        decimal_mark = "," if text.rfind(",") > text.rfind(".") else "."
        thousands_mark = "." if decimal_mark == "," else ","
        text = text.replace(thousands_mark, "").replace(decimal_mark, ".")
    elif "," in text or "." in text:
        mark = "," if "," in text else "."
        tail = text.rsplit(mark, 1)[-1]
        if len(tail) == 3 and tail.isdigit():
            text = text.replace(mark, "")
        else:
            text = text.replace(mark, ".")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"не удалось разобрать цену «{value}»") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"цена должна быть больше нуля: «{value}»")
    return amount


def _find_header(
    rows: list[SheetRow], required: dict[str, tuple[str, ...]], *, search_rows: int = 30
) -> tuple[int, dict[str, str]]:
    for row_index, row in enumerate(rows[:search_rows]):
        normalized = {
            column: normalize_header(value) for column, value in row.cells.items()
        }
        found: dict[str, str] = {}
        for field, names in required.items():
            aliases = {normalize_header(name) for name in names}
            for column, value in normalized.items():
                if value in aliases:
                    found[field] = column
                    break
        if len(found) == len(required):
            return row_index, found
    raise ImportErrorMessage(
        "В таблице SKU не найдена строка заголовков: "
        + ", ".join(next(iter(names)) for names in required.values())
    )


def _get(row: SheetRow, columns: dict[str, str], field: str) -> str:
    return row.cells.get(columns.get(field, ""), "").strip()


class MappingCatalog:
    def __init__(self) -> None:
        self.egor: list[ProductMapping] = []
        self.etalon: list[ProductMapping] = []
        self.manual_prices: list[dict[str, str]] = []
        self.egor_by_name: dict[str, list[ProductMapping]] = defaultdict(list)
        self.etalon_by_name: dict[str, list[ProductMapping]] = defaultdict(list)
        self.moysklad_by_sku: dict[str, tuple[str, str]] = {}

    @classmethod
    def load(cls, path: Path) -> "MappingCatalog":
        sheets = _read_xlsx(path)
        egor_sheet = sheets.get("Егор источник")
        etalon_sheet = sheets.get("Эталон источник")
        if egor_sheet is None or etalon_sheet is None:
            raise ImportErrorMessage(
                "В таблице SKU нужны листы «Егор источник» и «Эталон источник»"
            )

        result = cls()
        egor_header_index, egor_columns = _find_header(
            egor_sheet,
            {
                "sku": ("SKU",),
                "name": ("Наименование позиции",),
                "market": ("Маркер рынка",),
                "identifier": ("ID записи",),
            },
        )
        for row in egor_sheet[egor_header_index + 1 :]:
            sku = _get(row, egor_columns, "sku")
            name = _get(row, egor_columns, "name")
            if not sku or not name:
                continue
            mapping = ProductMapping(
                sku=sku,
                name=name,
                market=_market_from_egor(_get(row, egor_columns, "market")),
                identifier=_get(row, egor_columns, "identifier"),
            )
            result.egor.append(mapping)
            key = normalize_name(name)
            if key:
                result.egor_by_name[key].append(mapping)

        etalon_header_index, etalon_columns = _find_header(
            etalon_sheet,
            {
                "sku": ("SKU",),
                "name": ("Наименование позиции",),
                "market": ("Маркер рынка", "Тип поставки"),
                "identifier": ("ID записи",),
                "match_type": ("Тип сопоставления",),
            },
        )
        for row in etalon_sheet[etalon_header_index + 1 :]:
            sku = _get(row, etalon_columns, "sku")
            name = _get(row, etalon_columns, "name")
            if not sku or not name:
                continue
            match_type = _get(row, etalon_columns, "match_type").casefold()
            if match_type not in {"exact", "alternate_color"}:
                match_type = "exact"
            market = _market_from_etalon(_get(row, etalon_columns, "market"))
            if market == "unknown":
                market = default_market(name)
            mapping = ProductMapping(
                sku=sku,
                name=name,
                market=market,
                identifier=_get(row, etalon_columns, "identifier"),
                match_type=match_type,
            )
            result.etalon.append(mapping)
            key = normalize_name(name)
            if key:
                result.etalon_by_name[key].append(mapping)

        crosswalk_rows = sheets.get("Сопоставление")
        if crosswalk_rows is None:
            raise ImportErrorMessage(
                "В таблице SKU нужен лист «Сопоставление» с ID товаров МойСклад"
            )
        result._validate_moysklad_sku_assignments(crosswalk_rows)
        result._load_moysklad_products(crosswalk_rows)
        manual_sheet = sheets.get("Ручная цена")
        if manual_sheet is None:
            raise ImportErrorMessage(
                "В таблице SKU нужен лист «Ручная цена». "
                "Сначала запустите синхронизацию с МойСклад."
            )
        result._load_manual_prices(manual_sheet)
        if not result.egor or not result.etalon:
            raise ImportErrorMessage("В таблице SKU не найдены сопоставленные позиции")
        return result

    @staticmethod
    def _validate_moysklad_sku_assignments(rows: list[SheetRow]) -> None:
        if not rows:
            raise ImportErrorMessage(
                "Лист «Сопоставление» пуст: добавьте строку заголовков "
                "и ID товаров МойСклад"
            )
        try:
            header_index, columns = _find_header(
                rows,
                {
                    "sku": ("SKU",),
                    "moysklad_id": ("ID товара МойСклад",),
                    "moysklad_name": ("Название товара МойСклад",),
                },
            )
        except ImportErrorMessage as error:
            raise ImportErrorMessage(
                "На листе «Сопоставление» нужны колонки SKU, "
                "ID товара МойСклад и Название товара МойСклад"
            ) from error

        assignments: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
        for row in rows[header_index + 1 :]:
            sku = _get(row, columns, "sku").strip().upper()
            moysklad_id = _get(row, columns, "moysklad_id")
            if not sku or not moysklad_id:
                continue
            assignments[sku].append(
                (row.number, moysklad_id, _get(row, columns, "moysklad_name"))
            )

        conflicts = []
        for sku, entries in assignments.items():
            ids = {moysklad_id for _, moysklad_id, _ in entries}
            if len(ids) < 2:
                continue
            details = "; ".join(
                f"строка {row_number}: {name or 'без названия'} (ID {moysklad_id})"
                for row_number, moysklad_id, name in entries
            )
            conflicts.append(f"{sku}: {details}")

        if conflicts:
            raise ImportErrorMessage(
                "Один SKU связан с разными товарами МойСклад в листе "
                "«Сопоставление». Исправьте дубли перед сборкой прайса:\n- "
                + "\n- ".join(conflicts)
            )

    def _load_moysklad_products(self, rows: list[SheetRow]) -> None:
        header_index, columns = _find_header(
            rows,
            {
                "sku": ("SKU",),
                "moysklad_id": ("ID товара МойСклад",),
                "moysklad_name": ("Название товара МойСклад",),
            },
        )
        for row in rows[header_index + 1 :]:
            sku = _get(row, columns, "sku").strip().upper()
            moysklad_id = _get(row, columns, "moysklad_id")
            moysklad_name = _get(row, columns, "moysklad_name")
            if not sku or not moysklad_id:
                continue
            previous = self.moysklad_by_sku.get(sku)
            current = (moysklad_id, moysklad_name)
            if previous and previous[0] != moysklad_id:
                raise ImportErrorMessage(
                    f"SKU {sku} связан с разными ID товаров МойСклад"
                )
            self.moysklad_by_sku[sku] = current

    def _load_manual_prices(self, rows: list[SheetRow]) -> None:
        header_index, columns = _find_header(
            rows,
            {
                "sku": ("SKU",),
                "moysklad_id": ("ID товара МойСклад",),
                "moysklad_name": ("Название товара МойСклад",),
                "market": ("Регион", "Рынок"),
                "price": ("Цена, ₽", "Цена"),
            },
        )
        seen: dict[tuple[str, str], tuple[str, str]] = {}
        for row in rows[header_index + 1 :]:
            sku = _get(row, columns, "sku").strip().upper()
            raw_price = _get(row, columns, "price")
            if not sku or not raw_price:
                continue
            moysklad_id = _get(row, columns, "moysklad_id")
            moysklad_name = _get(row, columns, "moysklad_name")
            product = self.moysklad_by_sku.get(sku)
            if not product or not moysklad_id or product[0] != moysklad_id:
                raise ImportErrorMessage(
                    f"Лист «Ручная цена», строка {row.number}: SKU {sku} "
                    "не совпадает с ID товара в листе «Сопоставление»"
                )
            if product[1] and moysklad_name and product[1] != moysklad_name:
                raise ImportErrorMessage(
                    f"Лист «Ручная цена», строка {row.number}: название товара "
                    "не совпадает с листом «Сопоставление»"
                )
            market = _get(row, columns, "market").strip().casefold()
            if market not in {"eu", "rst", "both", "eu/rst", "rst/eu"}:
                raise ImportErrorMessage(
                    f"Лист «Ручная цена», строка {row.number}: укажите регион EU, РСТ или оба"
                )
            try:
                price = _parse_price(raw_price)
            except ValueError as error:
                raise ImportErrorMessage(
                    f"Лист «Ручная цена», строка {row.number}: {error}"
                ) from None
            if price is None:
                continue
            normalized_market = "both" if market in {"both", "eu/rst", "rst/eu"} else market
            key = (sku, normalized_market)
            value = (moysklad_id, _format_price(price))
            if key in seen and seen[key] != value:
                raise ImportErrorMessage(
                    f"Лист «Ручная цена»: для SKU {sku} и рынка "
                    f"{normalized_market} указаны разные цены или товары"
                )
            seen[key] = value
            self.manual_prices.append(
                {
                    "sku": sku,
                    "market": normalized_market,
                    "price": _format_price(price),
                    "name": moysklad_name or product[1],
                    "moysklad_id": moysklad_id,
                }
            )

    def _load_confirmed_etalon_aliases(self, rows: list[SheetRow]) -> None:
        if not rows:
            return
        try:
            header_index, columns = _find_header(
                rows,
                {
                    "sku": ("SKU",),
                    "egor_name": ("Позиция из «Егора»", "Позиция из Егора"),
                    "egor_market": ("Маркер рынка",),
                    "confirmed_etalon": (
                        "Название из «Эталона» (подтверждено)",
                        "Название из Эталона подтверждено",
                    ),
                },
            )
        except ImportErrorMessage:
            return
        for row in rows[header_index + 1 :]:
            sku = _get(row, columns, "sku")
            name = _get(row, columns, "confirmed_etalon")
            if not sku or not name:
                continue
            # The unconfirmed candidate column is deliberately never read.
            market = _market_from_egor(_get(row, columns, "egor_market"))
            mapping = ProductMapping(sku=sku, name=name, market=market)
            self.etalon.append(mapping)
            key = normalize_name(name)
            if key:
                self.etalon_by_name[key].append(mapping)

    @staticmethod
    def _token_key(name: str) -> tuple[str, ...]:
        return tuple(sorted(normalize_name(name).split()))

    def _name_candidates(
        self, name: str, rows: list[ProductMapping], index: dict[str, list[ProductMapping]]
    ) -> list[ProductMapping]:
        key = normalize_name(name)
        exact = index.get(key, [])
        if exact:
            return exact
        token_key = self._token_key(name)
        if not token_key:
            return []
        matches = [item for item in rows if self._token_key(item.name) == token_key]
        if not matches:
            matches = [item for item in rows if matching_key(item.name) == matching_key(name)]
        if not matches:
            matches = [item for item in rows if item.match_type == "alternate_color"
                       and alternate_match(name, item.name)]
        return matches

    def resolve_egor(self, name: str, market: str) -> tuple[ProductMapping | None, str]:
        matches = self._name_candidates(name, self.egor, self.egor_by_name)
        if not matches:
            return None, ""
        same_market = [item for item in matches if item.market == market]
        if not same_market:
            return None, "region_mismatch"
        matches = same_market
        skus = {item.sku for item in matches}
        if len(skus) != 1:
            return None, "ambiguous"
        sku = next(iter(skus))
        selected = next(item for item in matches if item.sku == sku)
        return selected, "matched"

    def resolve_etalon(
        self, name: str, market: str
    ) -> tuple[ProductMapping | None, str]:
        matches = self._name_candidates(name, self.etalon, self.etalon_by_name)
        if not matches:
            return None, ""
        if market in {"eu", "rst"}:
            same_market = [item for item in matches if item.market in {market, "both"}]
            if same_market:
                matches = same_market
            else:
                return None, "region_mismatch"
        elif market == "both":
            same_market = [item for item in matches if item.market == "both"]
            if same_market:
                matches = same_market
        skus = {item.sku for item in matches}
        if len(skus) != 1:
            return None, "ambiguous"
        sku = next(iter(skus))
        matches = [item for item in matches if item.sku == sku]
        exact = [item for item in matches if item.match_type == "exact"]
        selected = exact[0] if exact else matches[0]
        return selected, "matched"

    def suggestions(self, name: str, *, source: str, limit: int = 3) -> str:
        rows = self.egor if source == "egor" else self.etalon
        wanted = normalize_name(name)
        choices: dict[tuple[str, str], tuple[float, ProductMapping]] = {}
        for item in rows:
            candidate = normalize_name(item.name)
            score = difflib.SequenceMatcher(None, wanted, candidate).ratio()
            key = (item.sku, item.name)
            if score >= 0.48 and (key not in choices or score > choices[key][0]):
                choices[key] = (score, item)
        best = sorted(choices.values(), key=lambda item: item[0], reverse=True)[:limit]
        return "; ".join(f"{item.sku}: {item.name}" for _, item in best)


def _egor_name_and_market(raw_name: str) -> tuple[str, str]:
    market = _market_from_egor(raw_name)
    name = re.sub(r"^[^0-9A-Za-zА-Яа-яЁё]+", "", raw_name).strip()
    if not any(flag in raw_name for flag in ("🇷🇺", "🇪🇺", "🇰🇼")):
        default = default_market(name)
        if default != "unknown":
            market = default
    return name, market


def _read_egor(path: Path) -> list[tuple[int, str, str, str, Decimal]]:
    if not path.is_file():
        raise ImportErrorMessage(f"Не найден текстовый файл Егора: {path}")
    if path.suffix.casefold() == ".rtf":
        raise ImportErrorMessage(
            "Сохраните пост Егора как обычный UTF-8 .txt: RTF формат не принимается"
        )
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        raise ImportErrorMessage(f"Не удалось прочитать файл Егора: {error}") from None

    products: list[tuple[int, str, str, str, Decimal]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = PRICE_LINE.match(line.strip())
        if not match:
            continue
        raw_name = match.group("name").strip()
        name, market = _egor_name_and_market(raw_name)
        if not name:
            continue
        try:
            price = _parse_price(match.group("price"))
        except ValueError as error:
            raise ImportErrorMessage(
                f"Строка {line_number} в файле Егора: {error}"
            ) from None
        if price is not None:
            for expanded in expand_station_colors(name):
                products.append((line_number, expanded, market, raw_name, price))
    if not products:
        raise ImportErrorMessage(
            "В тексте Егора не найдены строки вида «название - цена»"
        )
    return products


def _read_etalon(
    path: Path,
) -> tuple[list[tuple[int, str, str, str]], list[tuple[int, str]]]:
    sheets = _read_xlsx(path)
    sheet = sheets.get("Лист1")
    if sheet is None and sheets:
        sheet = next(iter(sheets.values()))
    if sheet is None:
        raise ImportErrorMessage("В XLSX прайсе нет листа с позициями")

    priced: list[tuple[int, str, str, str]] = []
    unpriced: list[tuple[int, str]] = []
    blocks = (("B", "C", "D"), ("F", "G", "H"), ("J", "K", "L"))
    for row in sheet:
        for name_column, market_column, price_column in blocks:
            name = row.cells.get(name_column, "").strip()
            if not name:
                continue
            market_value = row.cells.get(market_column, "").strip()
            raw_price = row.cells.get(price_column, "").strip()
            try:
                price = _parse_price(raw_price)
            except ValueError:
                unpriced.append((row.number, name))
                continue
            if price is None:
                if re.search(r"\d", name) or market_value:
                    unpriced.append((row.number, name))
                continue
            priced.append((row.number, name, market_value, str(price)))

    # Лист2 in this price format is a list of products without prices.
    auxiliary = sheets.get("Лист2", [])
    for row in auxiliary:
        for column in ("A", "C"):
            name = row.cells.get(column, "").strip()
            if name and name not in {"-", "—", "–"}:
                unpriced.append((row.number, name))
    return priced, unpriced


def _format_price(price: Decimal) -> str:
    return format(price.normalize(), "f")


def _write_csv(path: Path, fields: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _review_dict(row: ReviewRow) -> dict[str, str]:
    return {
        "Источник": row.source,
        "Строка": row.row,
        "Позиция": row.name,
        "Регион": row.market,
        "Цена": row.price,
        "SKU": row.sku,
        "Статус": row.status,
        "Комментарий": row.detail,
        "Кандидаты из таблицы SKU": row.candidates,
        "Блокирует публикацию": "да" if row.blocking else "нет",
    }


def _build_import(
    egor_path: Path,
    etalon_path: Path,
    mapping: MappingCatalog,
) -> tuple[list[PriceRow], list[PriceRow], list[ReviewRow]]:
    egor_prices: list[PriceRow] = []
    etalon_prices: list[PriceRow] = []
    review: list[ReviewRow] = []

    egor_source_rows = _read_egor(egor_path)
    for line_number, name, market, _raw_name, price in egor_source_rows:
        match, result = mapping.resolve_egor(name, market)
        if match is None:
            ambiguous = result == "ambiguous"
            review.append(
                ReviewRow(
                    source="Егор",
                    row=str(line_number),
                    name=name,
                    market=market,
                    price=_format_price(price),
                    status="Неоднозначное сопоставление" if ambiguous else "Не найден SKU",
                    detail=(
                        "В таблице SKU найдено несколько подходящих артикулов"
                        if ambiguous
                        else "Позиция не добавлена в итоговый CSV без ручного SKU"
                    ),
                    candidates=mapping.suggestions(name, source="egor"),
                    blocking=True,
                )
            )
            continue
        egor_prices.append(
            PriceRow(
                sku=match.sku,
                market=market,
                price=price,
                name=name,
                source_id=match.identifier,
            )
        )

    egor_by_sku: dict[str, list[PriceRow]] = defaultdict(list)
    for row in egor_prices:
        egor_by_sku[row.sku].append(row)
    rejected_egor_skus: set[str] = set()
    for sku, rows in egor_by_sku.items():
        markets = {row.market for row in rows}
        names = {normalize_name(row.name) for row in rows}
        prices = {row.price for row in rows}
        if len(markets) > 1 or len(names) > 1 or len(prices) > 1:
            rejected_egor_skus.add(sku)
            for row in rows:
                review.append(
                    ReviewRow(
                        source="Егор",
                        row=";".join(
                            str(line_number)
                            for line_number, name, _, _, _ in egor_source_rows
                            if normalize_name(name) == normalize_name(row.name)
                        ),
                        name=row.name,
                        market=row.market,
                        price=_format_price(row.price),
                        sku=sku,
                        status="Несколько строк конфликтуют по одному SKU",
                        detail=(
                            "У одного SKU различаются название, регион или цена; "
                            "строки исключены из чернового CSV"
                        ),
                        blocking=True,
                    )
                )
    egor_prices = [row for row in egor_prices if row.sku not in rejected_egor_skus]
    egor_prices = list(
        {
            (row.sku, row.market): row
            for row in egor_prices
        }.values()
    )

    priced_rows, unpriced_rows = _read_etalon(etalon_path)
    for sheet_row, name, raw_market, raw_price in priced_rows:
        market = _market_from_etalon(raw_market)
        if market == "unknown":
            market = default_market(name)
        try:
            price = _parse_price(raw_price)
        except ValueError as error:
            review.append(
                ReviewRow(
                    source="Эталон",
                    row=str(sheet_row),
                    name=name,
                    market=market,
                    price=raw_price,
                    status="Некорректная цена",
                    detail=str(error),
                )
            )
            continue
        if price is None:
            continue
        match, result = mapping.resolve_etalon(name, market)
        if market == "kz":
            review.append(
                ReviewRow(
                    source="Эталон",
                    row=str(sheet_row),
                    name=name,
                    market=market,
                    price=_format_price(price),
                    status="Регион KZ исключён",
                    detail="Текущий прайс бота использует EU и РСТ",
                    sku=match.sku if match else "",
                )
            )
            continue
        if market == "unknown":
            review.append(
                ReviewRow(
                    source="Эталон",
                    row=str(sheet_row),
                    name=name,
                    market="не указан",
                    price=_format_price(price),
                    sku=match.sku if match else "",
                    status="Не указан регион",
                    detail="Цена не добавлена, пока для неё не определён рынок EU/РСТ",
                    candidates=mapping.suggestions(name, source="etalon"),
                )
            )
            continue
        if match is None:
            review.append(
                ReviewRow(
                    source="Эталон",
                    row=str(sheet_row),
                    name=name,
                    market=market,
                    price=_format_price(price),
                    status=(
                        "Неоднозначное сопоставление"
                        if result == "ambiguous"
                        else "Не найден SKU" if result != "region_mismatch" else "Регион не совпал"
                    ),
                    detail="Цена не перенесена в итоговый CSV без безопасного сопоставления",
                    candidates=mapping.suggestions(name, source="etalon"),
                )
            )
            continue
        etalon_prices.append(
            PriceRow(
                sku=match.sku,
                market=market,
                price=price,
                name=name,
                source_id=match.identifier,
                match_type=match.match_type,
            )
        )

    for sheet_row, name in unpriced_rows:
        match, _ = mapping.resolve_etalon(name, "unknown")
        review.append(
            ReviewRow(
                source="Эталон",
                row=str(sheet_row),
                name=name,
                sku=match.sku if match else "",
                status="Позиция без цены",
                detail="Не включена в прайс; строка оставлена для ручной проверки",
                candidates="" if match else mapping.suggestions(name, source="etalon"),
            )
        )

    etalon_groups: dict[tuple[str, str, str], list[PriceRow]] = defaultdict(list)
    for row in etalon_prices:
        etalon_groups[(row.sku, row.market, row.match_type)].append(row)
    rejected_etalon: set[tuple[str, str, str]] = set()
    for key, rows in etalon_groups.items():
        conflicting_prices = len({row.price for row in rows}) > 1
        conflicting_exact_names = (
            key[2] == "exact"
            and len({normalize_name(row.name) for row in rows}) > 1
        )
        if conflicting_prices or conflicting_exact_names:
            rejected_etalon.add(key)
            for row in rows:
                review.append(
                    ReviewRow(
                        source="Эталон",
                        row=";".join(
                            str(sheet_row)
                            for sheet_row, name, raw_market, raw_price in priced_rows
                            if normalize_name(name) == normalize_name(row.name)
                            and _market_from_etalon(raw_market) == row.market
                            and _parse_price(raw_price) == row.price
                        ),
                        name=row.name,
                        market=row.market,
                        price=_format_price(row.price),
                        sku=row.sku,
                        status=(
                            "Разные цены для одного SKU и региона"
                            if conflicting_prices
                            else "Разные точные названия для одного SKU"
                        ),
                        detail="Конфликтующие строки исключены из чернового CSV",
                    )
                )
    etalon_prices = [
        row
        for row in etalon_prices
        if (row.sku, row.market, row.match_type) not in rejected_etalon
    ]
    etalon_prices = list(
        {
            (row.sku, row.market, row.match_type): row
            for row in etalon_prices
        }.values()
    )
    return egor_prices, etalon_prices, review


def _csv_rows(
    rows: list[PriceRow], *, source: str, egor_stock: int
) -> tuple[tuple[str, ...], list[dict[str, str]]]:
    if source == "egor":
        fields = ("sku", "market", "price", "egor_id", "name", "egor_stock")
        values = [
            {
                "sku": row.sku,
                "market": row.market,
                "price": _format_price(row.price),
                "egor_id": row.source_id,
                "name": row.name,
                "egor_stock": str(egor_stock),
            }
            for row in rows
        ]
    else:
        fields = ("sku", "market", "price", "match_type", "etalon_id", "name")
        values = [
            {
                "sku": row.sku,
                "market": row.market,
                "price": _format_price(row.price),
                "match_type": row.match_type,
                "etalon_id": row.source_id,
                "name": row.name,
            }
            for row in rows
        ]
    values.sort(key=lambda row: (row["sku"], row["market"], row["price"]))
    return fields, values


def _publish(preview_directory: Path, price_directory: Path) -> None:
    price_directory.mkdir(parents=True, exist_ok=True)
    replacements: list[tuple[Path, Path]] = []
    for filename in ("egor.csv", "etalon.csv", "manual_prices.csv"):
        source = preview_directory / filename
        destination = price_directory / filename
        temporary = destination.with_name(destination.name + ".new")
        shutil.copyfile(source, temporary)
        replacements.append((temporary, destination))
    for temporary, destination in replacements:
        temporary.replace(destination)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Собрать черновые цены Егора и Эталона по таблице SKU."
    )
    parser.add_argument("--egor", required=True, type=Path, help="Пост Егора в UTF-8 .txt")
    parser.add_argument("--etalon", required=True, type=Path, help="Свежий прайс .xlsx")
    parser.add_argument(
        "--mapping", type=Path, default=DEFAULT_MAPPING, help="Экспорт таблицы SKU в .xlsx"
    )
    parser.add_argument(
        "--egor-stock",
        type=int,
        default=DEFAULT_EGOR_STOCK,
        help="Общий внешний запас Егора на одну позицию (по умолчанию 10)",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="После сборки заменить активные CSV в data/prices",
    )
    args = parser.parse_args()
    for attribute in ("egor", "etalon", "mapping"):
        value = getattr(args, attribute)
        setattr(args, attribute, value.expanduser().resolve())
    if args.egor_stock < 0:
        parser.error("--egor-stock не может быть отрицательным")

    try:
        mapping = MappingCatalog.load(args.mapping)
        egor_rows, etalon_rows, review = _build_import(
            args.egor, args.etalon, mapping
        )
        stamp = datetime.now(BUSINESS_TIMEZONE).strftime("%Y-%m-%d_%H%M%S")
        preview_directory = DEFAULT_PREVIEW_ROOT / stamp
        preview_directory.mkdir(parents=True, exist_ok=True)

        egor_fields, egor_csv = _csv_rows(
            egor_rows, source="egor", egor_stock=args.egor_stock
        )
        etalon_fields, etalon_csv = _csv_rows(
            etalon_rows, source="etalon", egor_stock=args.egor_stock
        )
        _write_csv(preview_directory / "egor.csv", egor_fields, egor_csv)
        _write_csv(preview_directory / "etalon.csv", etalon_fields, etalon_csv)
        _write_csv(
            preview_directory / "manual_prices.csv",
            ("sku", "market", "price", "name", "moysklad_id"),
            mapping.manual_prices,
        )
        review.sort(key=lambda row: (row.source, row.row, row.name, row.status))
        review_rows = [_review_dict(row) for row in review]
        _write_csv(
            preview_directory / "review.csv",
            REVIEW_FIELDS,
            review_rows,
        )
        try:
            from sync_moysklad_mapping import SyncError, write_review_sheet

            write_review_sheet(args.mapping, review_rows)
        except SyncError as error:
            raise ImportErrorMessage(str(error)) from None

        blocking = [row for row in review if row.blocking]
        print(f"Черновик: {preview_directory}")
        print(f"Егор: {len(egor_csv)} строк; Эталон: {len(etalon_csv)} строк")
        print(
            f"Строк в review.csv: {len(review)}; не включаются в новые CSV: "
            f"{len(blocking)}"
        )
        print(f"Лист «Проверить» обновлён в {args.mapping}")
        if args.publish:
            _publish(preview_directory, PRICE_DIRECTORY)
            print(f"Опубликовано в {PRICE_DIRECTORY}")
            if blocking:
                print(
                    f"В новый снимок не включено {len(blocking)} строк для ручной "
                    "проверки. Старые строки из предыдущих CSV не сохраняются; "
                    "SKU и сопоставления остаются в таблице.",
                    file=sys.stderr,
                )
        else:
            print("Это черновик; рабочие CSV не изменялись. Для применения добавьте --publish.")
        return 0
    except (ImportErrorMessage, OSError, zipfile.BadZipFile) as error:
        print(f"Ошибка импорта: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
