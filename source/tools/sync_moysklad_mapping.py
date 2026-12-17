"""Refresh SKU-to-MoySklad data in the local price mapping workbook."""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAPPING = PROJECT_ROOT / "data" / "prices" / "sku_mapping.xlsx"
MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
WORKSHEET_REL = f"{REL_NS}/worksheet"
XML_SPACE = "http://www.w3.org/XML/1998/namespace"

ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)


class SyncError(Exception):
    """Safe user-facing error for the synchronization command."""


def _read_local_token() -> None:
    """Load only the MoySklad token from the project .env without printing it."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        key, separator, value = line.partition("=")
        if not separator or key.strip() != "MOYSKLAD_TOKEN":
            continue
        if os.getenv("MOYSKLAD_TOKEN"):
            return
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ["MOYSKLAD_TOKEN"] = value
        return


def _column_number(reference: str) -> int:
    value = 0
    for character in re.match(r"[A-Z]+", reference.upper()).group(0):
        value = value * 26 + ord(character) - 64
    return value


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _cell_reference(cell: ET.Element) -> str:
    return cell.attrib.get("r", "")


def _write_cell(row: ET.Element, reference: str, value: str) -> None:
    cell = next(
        (item for item in row.findall(f"{{{MAIN_NS}}}c") if _cell_reference(item) == reference),
        None,
    )
    if cell is None:
        cell = ET.Element(f"{{{MAIN_NS}}}c", {"r": reference})
        column_number = _column_number(reference)
        cells = list(row.findall(f"{{{MAIN_NS}}}c"))
        insert_at = next(
            (
                row.index(item)
                for item in cells
                if _column_number(_cell_reference(item)) > column_number
            ),
            len(row),
        )
        row.insert(insert_at, cell)
    for child in list(cell):
        cell.remove(child)
    cell.attrib["t"] = "inlineStr"
    inline = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
    text = ET.SubElement(inline, f"{{{MAIN_NS}}}t")
    if value != value.strip():
        text.set(f"{{{XML_SPACE}}}space", "preserve")
    text.text = value


def _row_by_number(sheet_data: ET.Element, number: int) -> ET.Element | None:
    return next(
        (
            row
            for row in sheet_data.findall(f"{{{MAIN_NS}}}row")
            if row.attrib.get("r") == str(number)
        ),
        None,
    )


def _new_row(sheet_data: ET.Element, number: int, styles: dict[str, str] | None = None):
    row = ET.Element(f"{{{MAIN_NS}}}row", {"r": str(number)})
    if styles:
        for column, style in styles.items():
            cell = ET.SubElement(
                row,
                f"{{{MAIN_NS}}}c",
                {"r": f"{column}{number}", "s": style},
            )
    existing = list(sheet_data.findall(f"{{{MAIN_NS}}}row"))
    position = next(
        (
            sheet_data.index(item)
            for item in existing
            if int(item.attrib.get("r", "0")) > number
        ),
        len(sheet_data),
    )
    sheet_data.insert(position, row)
    return row


def _set_dimension(root: ET.Element, last_column: int, last_row: int) -> None:
    dimension = root.find(f"{{{MAIN_NS}}}dimension")
    if dimension is None:
        dimension = ET.Element(f"{{{MAIN_NS}}}dimension")
        root.insert(0, dimension)
    dimension.set("ref", f"A1:{_column_name(last_column)}{max(1, last_row)}")


def _sheet_map(package: zipfile.ZipFile):
    workbook = ET.fromstring(package.read("xl/workbook.xml"))
    relationships = ET.fromstring(package.read("xl/_rels/workbook.xml.rels"))
    targets = {
        item.attrib["Id"]: item.attrib["Target"]
        for item in relationships.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
    }
    sheet_paths = {}
    for sheet in workbook.findall(f"{{{MAIN_NS}}}sheets/{{{MAIN_NS}}}sheet"):
        target = targets[sheet.attrib[f"{{{REL_NS}}}id"]]
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        sheet_paths[sheet.attrib["name"]] = path
    return workbook, relationships, sheet_paths


def _string_cell(reference: str, text: str, style: str | None = None) -> ET.Element:
    attributes = {"r": reference, "t": "inlineStr"}
    if style:
        attributes["s"] = style
    cell = ET.Element(f"{{{MAIN_NS}}}c", attributes)
    inline = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
    value = ET.SubElement(inline, f"{{{MAIN_NS}}}t")
    value.text = text
    return cell


def _manual_sheet_xml(products: list[dict[str, str]]) -> bytes:
    root = ET.Element(f"{{{MAIN_NS}}}worksheet")
    root.append(ET.Element(f"{{{MAIN_NS}}}dimension", {"ref": f"A1:F{max(4, len(products) + 4)}"}))
    views = ET.SubElement(root, f"{{{MAIN_NS}}}sheetViews")
    ET.SubElement(views, f"{{{MAIN_NS}}}sheetView", {"workbookViewId": "0"})
    ET.SubElement(root, f"{{{MAIN_NS}}}sheetFormatPr", {"defaultRowHeight": "18"})
    cols = ET.SubElement(root, f"{{{MAIN_NS}}}cols")
    for number, width in enumerate((38, 18, 54, 14, 16, 42), start=1):
        ET.SubElement(
            cols,
            f"{{{MAIN_NS}}}col",
            {"min": str(number), "max": str(number), "width": str(width), "customWidth": "1"},
        )
    sheet_data = ET.SubElement(root, f"{{{MAIN_NS}}}sheetData")
    values = {
        4: {
            "A": "ID товара МойСклад",
            "B": "SKU",
            "C": "Название товара МойСклад",
            "D": "Регион",
            "E": "Цена, ₽",
            "F": "Комментарий",
        },
    }
    for offset, product in enumerate(products, start=5):
        values[offset] = {
            "A": product.get("moysklad_id", ""),
            "B": product.get("sku", ""),
            "C": product.get("name", ""),
            "D": product.get("market", ""),
            "E": product.get("price", ""),
            "F": product.get("comment", ""),
        }
    for row_number, cells in values.items():
        row = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": str(row_number)})
        for column, value in cells.items():
            row.append(_string_cell(f"{column}{row_number}", value))
    ET.SubElement(
        root,
        f"{{{MAIN_NS}}}pageMargins",
        {"left": "0.7", "right": "0.7", "top": "0.75", "bottom": "0.75", "header": "0.3", "footer": "0.3"},
    )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _update_existing_sheet(
    xml: bytes,
    parsed_rows,
    headers: dict[str, str],
    product_by_sku: dict[str, dict[str, str]],
    *,
    append_rows: list[dict[str, str]] | None = None,
) -> bytes:
    root = ET.fromstring(xml)
    sheet_data = root.find(f"{{{MAIN_NS}}}sheetData")
    if sheet_data is None:
        raise SyncError("В XLSX у листа отсутствует таблица строк")
    for row in parsed_rows:
        if row.number < 1:
            continue
        sku = row.cells.get(headers["sku"], "").strip().upper()
        product = product_by_sku.get(sku)
        if not sku or not product:
            continue
        xml_row = _row_by_number(sheet_data, row.number)
        if xml_row is None:
            continue
        for field in ("moysklad_id", "moysklad_name"):
            column = headers.get(field)
            if column:
                _write_cell(xml_row, f"{column}{row.number}", product[field])

    last_row = max((row.number for row in parsed_rows), default=1)
    for data in append_rows or []:
        last_row += 1
        row_styles = {}
        template_row = _row_by_number(sheet_data, parsed_rows[-1].number) if parsed_rows else None
        if template_row is not None:
            row_styles = {
                _column_name(_column_number(_cell_reference(cell))): cell.attrib["s"]
                for cell in template_row.findall(f"{{{MAIN_NS}}}c")
                if "s" in cell.attrib and _cell_reference(cell)
            }
        xml_row = _new_row(sheet_data, last_row, row_styles)
        for column, value in data.items():
            _write_cell(xml_row, f"{column}{last_row}", value)

    all_cells = [
        cell.attrib.get("r", "")
        for row in sheet_data.findall(f"{{{MAIN_NS}}}row")
        for cell in row.findall(f"{{{MAIN_NS}}}c")
    ]
    last_column = max((_column_number(ref) for ref in all_cells if ref), default=1)
    _set_dimension(root, last_column, last_row)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _new_manual_sheet(
    package, products: list[dict[str, str]]
) -> tuple[str, bytes, bytes, bytes, bytes]:
    workbook, relationships, _ = _sheet_map(package)
    sheet_ids = [int(item.attrib.get("sheetId", "0")) for item in workbook.findall(f"{{{MAIN_NS}}}sheets/{{{MAIN_NS}}}sheet")]
    rel_ids = [item.attrib.get("Id", "") for item in relationships.findall(f"{{{PACKAGE_REL_NS}}}Relationship")]
    next_sheet_id = max(sheet_ids, default=0) + 1
    used_rel = {int(match.group(1)) for value in rel_ids if (match := re.fullmatch(r"rId(\d+)", value))}
    next_rel_id = 1
    while next_rel_id in used_rel:
        next_rel_id += 1
    rel_id = f"rId{next_rel_id}"
    workbook.find(f"{{{MAIN_NS}}}sheets").append(
        ET.Element(
            f"{{{MAIN_NS}}}sheet",
            {"name": "Ручная цена", "sheetId": str(next_sheet_id), f"{{{REL_NS}}}id": rel_id},
        )
    )
    relationships.append(
        ET.Element(
            f"{{{PACKAGE_REL_NS}}}Relationship",
            {"Id": rel_id, "Type": WORKSHEET_REL, "Target": f"worksheets/sheet{next_sheet_id}.xml"},
        )
    )
    content_types = ET.fromstring(package.read("[Content_Types].xml"))
    content_types.append(
        ET.Element(
            f"{{{CONTENT_NS}}}Override",
            {
                "PartName": f"/xl/worksheets/sheet{next_sheet_id}.xml",
                "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
            },
        )
    )
    return (
        f"xl/worksheets/sheet{next_sheet_id}.xml",
        _manual_sheet_xml(products),
        ET.tostring(workbook, encoding="utf-8", xml_declaration=True),
        ET.tostring(relationships, encoding="utf-8", xml_declaration=True),
        ET.tostring(content_types, encoding="utf-8", xml_declaration=True),
    )


def _review_sheet_xml(rows: list[dict[str, str]]) -> bytes:
    columns = (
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
    root = ET.Element(f"{{{MAIN_NS}}}worksheet")
    last_row = max(4, len(rows) + 4)
    root.append(
        ET.Element(f"{{{MAIN_NS}}}dimension", {"ref": f"A1:J{last_row}"})
    )
    views = ET.SubElement(root, f"{{{MAIN_NS}}}sheetViews")
    ET.SubElement(views, f"{{{MAIN_NS}}}sheetView", {"workbookViewId": "0"})
    ET.SubElement(root, f"{{{MAIN_NS}}}sheetFormatPr", {"defaultRowHeight": "18"})
    cols = ET.SubElement(root, f"{{{MAIN_NS}}}cols")
    for number, width in enumerate((16, 12, 45, 14, 14, 18, 30, 55, 60, 22), start=1):
        ET.SubElement(
            cols,
            f"{{{MAIN_NS}}}col",
            {"min": str(number), "max": str(number), "width": str(width), "customWidth": "1"},
        )
    sheet_data = ET.SubElement(root, f"{{{MAIN_NS}}}sheetData")
    title = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": "1"})
    title.append(_string_cell("A1", "Проверить"))
    note = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": "2"})
    note.append(
        _string_cell(
            "A2",
            "Позиции из последнего импорта, требующие проверки. Исправляйте сопоставления на листах источников, затем повторите импорт.",
        )
    )
    header = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": "4"})
    for index, value in enumerate(columns, start=1):
        header.append(_string_cell(f"{_column_name(index)}4", value))
    for row_number, values in enumerate(rows, start=5):
        row = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": str(row_number)})
        for index, key in enumerate(columns, start=1):
            row.append(
                _string_cell(
                    f"{_column_name(index)}{row_number}",
                    str(values.get(key, "") or ""),
                )
            )
    ET.SubElement(
        root,
        f"{{{MAIN_NS}}}pageMargins",
        {"left": "0.7", "right": "0.7", "top": "0.75", "bottom": "0.75", "header": "0.3", "footer": "0.3"},
    )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_review_sheet(mapping_path: Path, rows: list[dict[str, str]]) -> None:
    """Replace the workbook's «Проверить» sheet with the latest import review."""
    mapping_path = Path(mapping_path)
    temporary_path = mapping_path.with_name(mapping_path.name + ".review.tmp")
    try:
        with zipfile.ZipFile(mapping_path, "r") as source:
            workbook, relationships, sheet_paths = _sheet_map(source)
            review_xml = _review_sheet_xml(rows)
            replacements = {}
            if "Проверить" in sheet_paths:
                review_path = sheet_paths["Проверить"]
            else:
                sheet_ids = [
                    int(item.attrib.get("sheetId", "0"))
                    for item in workbook.findall(f"{{{MAIN_NS}}}sheets/{{{MAIN_NS}}}sheet")
                ]
                rel_ids = [
                    item.attrib.get("Id", "")
                    for item in relationships.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
                ]
                next_sheet_id = max(sheet_ids, default=0) + 1
                used_rel = {
                    int(match.group(1))
                    for value in rel_ids
                    if (match := re.fullmatch(r"rId(\d+)", value))
                }
                next_rel_id = 1
                while next_rel_id in used_rel:
                    next_rel_id += 1
                rel_id = f"rId{next_rel_id}"
                review_path = f"xl/worksheets/sheet{next_sheet_id}.xml"
                workbook.find(f"{{{MAIN_NS}}}sheets").append(
                    ET.Element(
                        f"{{{MAIN_NS}}}sheet",
                        {
                            "name": "Проверить",
                            "sheetId": str(next_sheet_id),
                            f"{{{REL_NS}}}id": rel_id,
                        },
                    )
                )
                relationships.append(
                    ET.Element(
                        f"{{{PACKAGE_REL_NS}}}Relationship",
                        {
                            "Id": rel_id,
                            "Type": WORKSHEET_REL,
                            "Target": f"worksheets/sheet{next_sheet_id}.xml",
                        },
                    )
                )
                content_types = ET.fromstring(source.read("[Content_Types].xml"))
                content_types.append(
                    ET.Element(
                        f"{{{CONTENT_NS}}}Override",
                        {
                            "PartName": f"/{review_path}",
                            "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
                        },
                    )
                )
                replacements["xl/workbook.xml"] = ET.tostring(
                    workbook, encoding="utf-8", xml_declaration=True
                )
                replacements["xl/_rels/workbook.xml.rels"] = ET.tostring(
                    relationships, encoding="utf-8", xml_declaration=True
                )
                replacements["[Content_Types].xml"] = ET.tostring(
                    content_types, encoding="utf-8", xml_declaration=True
                )
            replacements[review_path] = review_xml
            with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as output:
                for item in source.infolist():
                    if item.filename in replacements:
                        output.writestr(item, replacements.pop(item.filename))
                    else:
                        output.writestr(item, source.read(item.filename))
                for extra_path, content in replacements.items():
                    output.writestr(extra_path, content)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError) as error:
        temporary_path.unlink(missing_ok=True)
        raise SyncError(f"Не удалось обновить лист «Проверить»: {type(error).__name__}") from None
    temporary_path.replace(mapping_path)


def _read_existing_manual(rows, existing_by_key: dict[tuple[str, str], dict[str, str]]) -> None:
    if not rows:
        return
    from daily_price_import import _find_header, _get, ImportErrorMessage

    try:
        header_index, columns = _find_header(
            rows,
            {
                "id": ("ID товара МойСклад",),
                "sku": ("SKU",),
                "name": ("Название товара МойСклад",),
                "market": ("Регион", "Рынок"),
                "price": ("Цена, ₽", "Цена"),
                "comment": ("Комментарий",),
            },
        )
    except ImportErrorMessage:
        return
    for row in rows[header_index + 1 :]:
        sku = _get(row, columns, "sku").strip().upper()
        if not sku:
            continue
        price = _get(row, columns, "price")
        comment = _get(row, columns, "comment")
        if not price and not comment:
            continue
        value = {
            "moysklad_id": _get(row, columns, "id"),
            "sku": sku,
            "name": _get(row, columns, "name"),
            "market": _get(row, columns, "market"),
            "price": price,
            "comment": comment,
        }
        key = (sku, value["market"].strip().casefold())
        if key in existing_by_key and existing_by_key[key] != value:
            raise SyncError(f"На листе «Ручная цена» дублируется SKU {sku}")
        existing_by_key[key] = value


def synchronize(mapping_path: Path, product_rows: list[dict]) -> tuple[int, int, int]:
    from daily_price_import import _find_header, _get, _read_xlsx

    sheets = _read_xlsx(mapping_path)
    required = {"Сопоставление", "Егор источник", "Эталон источник"}
    if not required.issubset(sheets):
        raise SyncError("В книге нужны листы «Сопоставление», «Егор источник» и «Эталон источник»")

    product_by_sku = {}
    duplicates = defaultdict(set)
    for item in product_rows:
        if item.get("archived", False):
            continue
        sku = str(item.get("article") or "").strip().upper()
        product_id = str(item.get("id") or "").strip()
        name = " ".join(str(item.get("name") or "").split())
        if not sku or not product_id:
            continue
        product = {"sku": sku, "moysklad_id": product_id, "moysklad_name": name}
        if sku in product_by_sku and product_by_sku[sku]["moysklad_id"] != product_id:
            duplicates[sku].update({product_by_sku[sku]["moysklad_id"], product_id})
        product_by_sku[sku] = product
    if duplicates:
        raise SyncError(
            "В МойСклад найдены повторяющиеся SKU у разных товаров: "
            + ", ".join(sorted(duplicates))
        )

    crosswalk = sheets["Сопоставление"]
    cross_index, cross_columns = _find_header(
        crosswalk,
        {
            "sku": ("SKU",),
            "id": ("ID товара МойСклад",),
            "name": ("Название товара МойСклад",),
        },
    )
    status_column = next(
        (
            column
            for column, value in crosswalk[cross_index].cells.items()
            if value.strip().casefold() == "статус проверки"
        ),
        None,
    )
    cross_by_sku: dict[str, list[int]] = defaultdict(list)
    cross_ids: dict[str, set[str]] = defaultdict(set)
    for row in crosswalk[cross_index + 1 :]:
        sku = _get(row, cross_columns, "sku").strip().upper()
        if sku:
            cross_by_sku[sku].append(row.number)
            value = _get(row, cross_columns, "id")
            if value:
                cross_ids[sku].add(value)
    conflicts = [sku for sku, ids in cross_ids.items() if len(ids) > 1]
    if conflicts:
        raise SyncError("В листе «Сопоставление» один SKU указан с разными ID: " + ", ".join(conflicts))

    egor_index, egor_columns = _find_header(
        sheets["Егор источник"],
        {"sku": ("SKU",), "price": ("Цена из источника, ₽", "Цена из источника")},
    )
    etalon_index, etalon_columns = _find_header(
        sheets["Эталон источник"],
        {"sku": ("SKU",), "price": ("Цена, ₽", "Цена")},
    )
    source_skus = set()
    for sheet_rows, header_index, columns in (
        (sheets["Егор источник"], egor_index, egor_columns),
        (sheets["Эталон источник"], etalon_index, etalon_columns),
    ):
        source_skus.update(
            _get(row, columns, "sku").strip().upper()
            for row in sheet_rows[header_index + 1 :]
            if _get(row, columns, "sku").strip() and _get(row, columns, "price").strip()
        )

    missing_crosswalk = [sku for sku in sorted(product_by_sku) if sku not in cross_by_sku]
    existing_manual: dict[tuple[str, str], dict[str, str]] = {}
    _read_existing_manual(sheets.get("Ручная цена", []), existing_manual)
    manual_skus = set(product_by_sku) - source_skus
    manual_products = []
    saved_by_sku: dict[str, list[dict[str, str]]] = defaultdict(list)
    for (sku, _market), saved in existing_manual.items():
        saved_by_sku[sku].append(saved)
    for sku in sorted(manual_skus | set(saved_by_sku)):
        saved_rows = saved_by_sku.get(sku, [])
        for saved in saved_rows:
            product = dict(product_by_sku.get(sku, saved))
            product.update(
                {
                    "market": saved.get("market", ""),
                    "price": saved.get("price", ""),
                    "comment": saved.get("comment", ""),
                }
            )
            manual_products.append(product)
        if sku in manual_skus and not any(
            not row.get("market") and not row.get("price") for row in saved_rows
        ):
            manual_products.append({**product_by_sku[sku], "market": "", "price": "", "comment": ""})

    temporary_path = mapping_path.with_name(mapping_path.name + ".sync.tmp")
    try:
        with zipfile.ZipFile(mapping_path, "r") as source:
            workbook, relationships, sheet_paths = _sheet_map(source)
            replacements: dict[str, bytes] = {}
            cross_append = []
            for sku in missing_crosswalk:
                product = product_by_sku[sku]
                values = {
                    cross_columns["sku"]: sku,
                    cross_columns["id"]: product["moysklad_id"],
                    cross_columns["name"]: product["moysklad_name"],
                }
                if status_column:
                    values[status_column] = "Добавлен из МойСклад"
                cross_append.append(values)
            replacements[sheet_paths["Сопоставление"]] = _update_existing_sheet(
                source.read(sheet_paths["Сопоставление"]),
                crosswalk[cross_index + 1 :],
                {
                    "sku": cross_columns["sku"],
                    "moysklad_id": cross_columns["id"],
                    "moysklad_name": cross_columns["name"],
                },
                product_by_sku,
                append_rows=cross_append,
            )

            def source_sheet_update(name, rows, header_index, columns, id_header, name_header=None):
                root = ET.fromstring(source.read(sheet_paths[name]))
                sheet_data = root.find(f"{{{MAIN_NS}}}sheetData")
                header_row_number = rows[header_index].number
                header_row = _row_by_number(sheet_data, header_row_number)
                if header_row is None:
                    raise SyncError(f"Не найдена строка заголовков на листе «{name}»")
                header_columns = {
                    cell_text.casefold(): column
                    for column, cell_text in rows[header_index].cells.items()
                    if cell_text.strip()
                }
                new_id_column = next(
                    (column for text, column in header_columns.items() if text == id_header.casefold()),
                    "",
                )
                new_name_column = next(
                    (column for text, column in header_columns.items() if name_header and text == name_header.casefold()),
                    "",
                )
                if not new_id_column:
                    next_column = max(
                        (_column_number(_cell_reference(cell)) for row in sheet_data.findall(f"{{{MAIN_NS}}}row") for cell in row.findall(f"{{{MAIN_NS}}}c") if _cell_reference(cell)),
                        default=1,
                    )
                    new_id_column = _column_name(next_column + 1)
                    _write_cell(header_row, f"{new_id_column}{header_row_number}", id_header)
                    if name_header:
                        new_name_column = _column_name(next_column + 2)
                        _write_cell(header_row, f"{new_name_column}{header_row_number}", name_header)
                elif name_header and not new_name_column:
                    raise SyncError(
                        f"На листе «{name}» найдена только одна из колонок "
                        "ID/названия МойСклад; поправьте заголовки вручную"
                    )
                last_row = max((row.number for row in rows), default=header_row_number)
                for data_row in rows[header_index + 1 :]:
                    sku = _get(data_row, columns, "sku").strip().upper()
                    product = product_by_sku.get(sku)
                    xml_row = _row_by_number(sheet_data, data_row.number)
                    if product and xml_row is not None:
                        _write_cell(xml_row, f"{new_id_column}{data_row.number}", product["moysklad_id"])
                        if new_name_column:
                            _write_cell(xml_row, f"{new_name_column}{data_row.number}", product["moysklad_name"])
                final_column = max(_column_number(new_id_column), _column_number(new_name_column) if new_name_column else 0)
                _set_dimension(root, final_column, last_row)
                return ET.tostring(root, encoding="utf-8", xml_declaration=True)

            replacements[sheet_paths["Егор источник"]] = source_sheet_update(
                "Егор источник", sheets["Егор источник"], egor_index, egor_columns,
                "ID товара МойСклад",
            )
            replacements[sheet_paths["Эталон источник"]] = source_sheet_update(
                "Эталон источник", sheets["Эталон источник"], etalon_index, etalon_columns,
                "ID товара МойСклад",
            )

            if "Ручная цена" in sheet_paths:
                manual_path = sheet_paths["Ручная цена"]
                replacements[manual_path] = _manual_sheet_xml(manual_products)
                new_xml = None
            else:
                (
                    manual_path,
                    manual_xml,
                    workbook_xml,
                    relationships_xml,
                    content_types_xml,
                ) = _new_manual_sheet(source, manual_products)
                replacements[manual_path] = manual_xml
                replacements["xl/workbook.xml"] = workbook_xml
                replacements["xl/_rels/workbook.xml.rels"] = relationships_xml
                replacements["[Content_Types].xml"] = content_types_xml

            with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as output:
                for item in source.infolist():
                    if item.filename in replacements:
                        output.writestr(item, replacements.pop(item.filename))
                    else:
                        output.writestr(item, source.read(item.filename))
                for extra_path, content in replacements.items():
                    output.writestr(extra_path, content)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError) as error:
        temporary_path.unlink(missing_ok=True)
        raise SyncError(f"Не удалось обновить книгу: {type(error).__name__}") from None

    temporary_path.replace(mapping_path)
    return len(product_by_sku), len(missing_crosswalk), len(manual_products)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Обновить SKU, ID и названия товаров в книге по МойСклад."
    )
    parser.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING, help="Рабочая книга XLSX")
    args = parser.parse_args()
    mapping_path = args.mapping.expanduser().resolve()
    if not mapping_path.is_file():
        parser.error(f"Не найден файл книги: {mapping_path}")

    _read_local_token()
    sys.path.insert(0, str(PROJECT_ROOT / "source"))
    try:
        from services.moysklad_client import get_all_rows

        products = get_all_rows("entity/assortment")
        updated_count, added_count, manual_count = synchronize(mapping_path, products)
    except Exception as error:
        message = str(error)
        if message.startswith("МойСклад вернул HTTP") or message in {
            "Не задан MOYSKLAD_TOKEN",
            "Не удалось получить ответ от МойСклад",
        }:
            print(f"Синхронизация отменена: {message}", file=sys.stderr)
        elif isinstance(error, SyncError):
            print(f"Синхронизация отменена: {message}", file=sys.stderr)
        else:
            print(f"Синхронизация отменена: {type(error).__name__}", file=sys.stderr)
        return 1

    print(f"Книга обновлена: {mapping_path}")
    print(f"Товаров с SKU в МойСклад: {updated_count}")
    print(f"Добавлено новых строк в «Сопоставление»: {added_count}")
    print(f"Позиций на листе «Ручная цена»: {manual_count}")
    print("В строках поставщиков обновлены ID и названия только для уже имеющихся SKU.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
