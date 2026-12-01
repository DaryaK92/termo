#!/usr/bin/env python3
"""Rebuild the initial catalog from the checked-in BIFF .xls workbook.

Only needed when preparing the seed; the deployed server does not need xlrd.
"""
import argparse
import json
from pathlib import Path
import sys

import xlrd

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = ROOT / "Производители и товары - adr, терморежим.xls"
OUTPUT = ROOT / "server" / "data" / "initial_catalog.json"
HEADERS = ("Производитель / Номенклатура", "Ед.", "Терморежим", "ADR", "Нетарифные меры", "HS code")


def text(cell):
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if cell.ctype == xlrd.XL_CELL_TEXT:
        return cell.value.strip()
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        value = cell.value
        return str(int(value)) if value.is_integer() else format(value, ".15g")
    raise ValueError(f"Unsupported Excel cell type {cell.ctype}; review the source before importing")


def extract(path=WORKBOOK):
    book = xlrd.open_workbook(str(path), formatting_info=True)
    sheet = book.sheet_by_name("Лист_1")
    if tuple(text(sheet.cell(0, c)) for c in range(6)) != HEADERS:
        raise ValueError("Unexpected column headings in the workbook")
    if sheet.ncols > 7 and any(text(sheet.cell(r, c)) for r in range(sheet.nrows) for c in range(7, sheet.ncols)):
        raise ValueError("Unexpected data after column G; update the importer first")

    catalog = {"source": path.name, "sheet": sheet.name, "manufacturers": []}
    manufacturer = None
    for row in range(1, sheet.nrows):
        cells = [text(sheet.cell(row, col)) if col < sheet.ncols else "" for col in range(7)]
        if not any(cells):
            continue
        if not cells[0]:
            raise ValueError(f"Row {row + 1} has values without a name")
        xf = book.xf_list[sheet.cell_xf_index(row, 0)]
        is_heading = bool(book.font_list[xf.font_index].bold) and not any(cells[1:])
        comments = [
            (xlrd.colname(col), sheet.cell_note_map[(row, col)].text.strip())
            for col in range(7) if (row, col) in sheet.cell_note_map
        ]
        if is_heading:
            manufacturer = {
                "name": cells[0],
                "notes": "\n\n".join(comment for _, comment in comments),
                "source_row": row + 1,
                "products": [],
            }
            catalog["manufacturers"].append(manufacturer)
            continue
        if manufacturer is None:
            raise ValueError(f"Product before the first manufacturer on row {row + 1}")
        notes = cells[6]
        for col, comment in comments:
            notes += ("\n\n" if notes else "") + f"Комментарий Excel ({col}): {comment}"
        manufacturer["products"].append({
            "name": cells[0],
            "unit": cells[1],
            "temperature": cells[2],
            "adr": cells[3],
            "non_tariff_measures": cells[4],
            "hs_code": cells[5],
            "notes": notes,
            "source_row": row + 1,
        })
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the checked-in seed differs from Excel")
    args = parser.parse_args()
    contents = json.dumps(extract(), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != contents:
            print("Initial catalog differs from Excel; run scripts/extract_excel.py", file=sys.stderr)
            return 1
    else:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(contents, encoding="utf-8")
    catalog = json.loads(contents)
    print(f"{len(catalog['manufacturers'])} manufacturers, {sum(len(m['products']) for m in catalog['manufacturers'])} products")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
