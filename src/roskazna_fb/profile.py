"""Профилирование книг: какие листы есть, их размеры, код формы и дата в шапке.

Результат — ``data/catalog/sheets.csv``. Используется для обзора макетов разных лет
и как вход для выбора парсера.
"""

from __future__ import annotations

import csv
import logging
import re

from .config import CATALOG_DIR, MEMBERS_CSV, ROOT
from .workbook import open_workbook

log = logging.getLogger(__name__)

SHEETS_CSV = CATALOG_DIR / "sheets.csv"

FORM_RE = re.compile(r"(?<!\d)(0503117|0507011|0507012|0507019|0507020|0507024|0507060|0503317|0503151|0507010|0507001)(?!\d)")
DATE_RE = re.compile(r"на\s+(\d{1,2})\s*[.]?\s*(\S+?)\s*[.]?\s*(\d{4})", re.I)
DATE_NUM_RE = re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{4})(?!\d)")
UNIT_RE = re.compile(r"(тыс\.?\s*руб|млн\.?\s*руб|млрд\.?\s*руб|руб(?:\.|л))", re.I)

SHEET_FIELDS = [
    "member_id", "file_id", "member_name", "sheet_index", "sheet_name", "hidden",
    "nrows", "ncols", "last_nonempty_row", "form_codes", "header_dates", "unit_hint", "head_text",
]


def profile_member(member: dict) -> list[dict]:
    path = ROOT / member["local_path"]
    wb = open_workbook(path, member["detected_format"])
    out = []
    for sh in wb.sheets:
        head = sh.text_head(40)
        out.append(
            {
                "member_id": member["member_id"],
                "file_id": member["file_id"],
                "member_name": member["member_name"],
                "sheet_index": sh.index,
                "sheet_name": sh.name,
                "hidden": int(sh.hidden),
                "nrows": sh.nrows,
                "ncols": sh.ncols,
                "last_nonempty_row": sh.last_nonempty_row(),
                "form_codes": ";".join(sorted(set(FORM_RE.findall(head)))),
                "header_dates": ";".join(sorted({"%s.%s.%s" % m for m in DATE_NUM_RE.findall(head)}))[:200],
                "unit_hint": ";".join(sorted({m.lower() for m in UNIT_RE.findall(head)})),
                "head_text": head.replace("\n", " | ")[:600],
            }
        )
    return out


def profile_all() -> list[dict]:
    with open(MEMBERS_CSV, newline="", encoding="utf-8") as fh:
        members = [m for m in csv.DictReader(fh) if m["detected_format"] in ("xls", "xlsx", "xlsb")]
    rows: list[dict] = []
    for i, m in enumerate(members, 1):
        try:
            rows.extend(profile_member(m))
        except Exception as exc:  # noqa: BLE001 — профилирование не должно падать на одном файле
            log.error("profile failed for %s (%s): %s", m["member_id"], m["member_name"], exc)
            rows.append({"member_id": m["member_id"], "file_id": m["file_id"], "member_name": m["member_name"], "sheet_name": f"ERROR: {exc}"})
        if i % 50 == 0:
            log.info("profiled %s/%s", i, len(members))
    with open(SHEETS_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SHEET_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows
