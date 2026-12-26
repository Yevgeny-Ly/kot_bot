"""Formatting rules for sku_mapping.xlsx. Styles refer to the workbook's styles.xml."""

import xml.etree.ElementTree as ET
import re

HEADER_STYLE = "3"
BODY_STYLE = "5"
ROW_HEIGHT = "18"
MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def style_existing_sheet(xml: bytes, header_row: int = 1) -> bytes:
    """Apply the shared styles without moving rows or changing cell values."""
    root = ET.fromstring(xml)
    data = root.find(f"{{{MAIN_NS}}}sheetData")
    if data is None:
        return xml
    for row in data.findall(f"{{{MAIN_NS}}}row"):
        number = int(row.get("r", "0"))
        row.set("ht", ROW_HEIGHT)
        row.set("customHeight", "1")
        for cell in row.findall(f"{{{MAIN_NS}}}c"):
            cell.set("s", HEADER_STYLE if number == header_row else BODY_STYLE)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def format_workbook(path):
    """Format every sheet of the existing mapping workbook."""
    import zipfile
    from sync_moysklad_mapping import _sheet_map

    temporary = path.with_suffix(".format.tmp")
    try:
        with zipfile.ZipFile(path) as source:
            _, _, paths = _sheet_map(source)
            targets = set(paths.values())
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as output:
                for item in source.infolist():
                    data = source.read(item.filename)
                    if item.filename in targets:
                        data = style_existing_sheet(data)
                    output.writestr(item, data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _has_content(row: ET.Element) -> bool:
    for cell in row.findall(f"{{{MAIN_NS}}}c"):
        if cell.find(f"{{{MAIN_NS}}}f") is not None:
            return True
        if any((value.text or "").strip() for value in cell.iter()
               if value.tag in {f"{{{MAIN_NS}}}v", f"{{{MAIN_NS}}}t"}):
            return True
    return False


def format_sheet(xml: bytes, header_row: int) -> bytes:
    root = ET.fromstring(xml)
    sheet_data = root.find(f"{{{MAIN_NS}}}sheetData")
    if sheet_data is None:
        return xml
    rows = list(sheet_data.findall(f"{{{MAIN_NS}}}row"))
    header = next(
        (row for row in rows if any(
            (value.text or "").strip() == "SKU"
            for value in row.iter(f"{{{MAIN_NS}}}t")
        )), None
    )
    if header is not None:
        header_row = int(header.get("r", str(header_row)))
    next_number = 1
    for row in rows:
        number = int(row.get("r", "0"))
        if number < header_row:
            sheet_data.remove(row)
            continue
        if number > header_row and not _has_content(row):
            sheet_data.remove(row)
            continue
        row.set("r", str(next_number))
        row.set("ht", ROW_HEIGHT)
        row.set("customHeight", "1")
        for cell in row.findall(f"{{{MAIN_NS}}}c"):
            reference = cell.get("r", "")
            column = re.match(r"[A-Z]+", reference)
            if column:
                cell.set("r", f"{column.group()}{next_number}")
            cell.set("s", HEADER_STYLE if number == header_row else BODY_STYLE)
        next_number += 1
    dimension = root.find(f"{{{MAIN_NS}}}dimension")
    if dimension is not None:
        end = dimension.get("ref", "A1").split(":")[-1]
        column = re.match(r"[A-Z]+", end)
        dimension.set("ref", f"A1:{column.group() if column else 'A'}{max(1, next_number - 1)}")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
