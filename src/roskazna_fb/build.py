"""Сборка базы данных DuckDB из скачанных и распакованных архивов.

Шаги:

1. Справочники и реестры (catalog.csv, files.csv, members.csv) → таблицы
   ``publication_type``, ``form``, ``sheet_role``, ``measure``, ``source_file``,
   ``catalog_card``, ``workbook``.
2. Каждый архив разбирается в отдельном процессе (``parse_file``): книги → листы →
   макет таблицы → строки и значения.
3. Листы группируются в отчёты по (архив, форма); определяется дата среза.
4. Строки и значения пишутся в ``report_row`` и ``report_value``.
5. Вычисляются ``report.is_latest`` и создаются витрины из ``sql/views.sql``.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import os
import re
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import duckdb

from . import forms, reference
from .config import CATALOG_CSV, DB_PATH, EXPORT_DIR, FILES_CSV, MEMBERS_CSV, ROOT
from .hierarchy import compute_leaves, mark_natproject_groups, row_kind
from .tables import code_width_profile, col_letter, detect_layout, iter_rows, resolve_codes, split_blocks
from .values import as_decimal, as_text, raw_text

log = logging.getLogger(__name__)

SQL_DIR = ROOT / "sql"
KNOWN_FORM_CODES = {f[0] for f in reference.FORMS}
MEASURE_UNIT = {m[0]: m[2] for m in reference.MEASURES}
WORKBOOK_FORMATS = ("xls", "xlsx", "xlsb")


# --------------------------------------------------------------------------
# Результаты разбора (передаются из рабочих процессов)
# --------------------------------------------------------------------------


@dataclass
class SheetResult:
    member_id: str
    member_name: str
    sheet_index: int
    sheet_name: str
    form_code: str
    section: str | None = None
    sheet_role: str | None = None
    title: str | None = None
    unit_raw: str | None = None
    unit_multiplier: int = 1
    unit_source: str = "sheet"
    flags: list[str] = field(default_factory=list)
    header_first_row: int | None = None
    header_last_row: int | None = None
    numbering_row: int | None = None
    data_first_row: int | None = None
    nrows: int = 0
    ncols: int = 0
    parser: str = "table"
    header_report_date: dt.date | None = None
    columns: list[dict] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)


@dataclass
class MemberStatus:
    member_id: str
    status: str
    message: str = ""


@dataclass
class FileResult:
    file_id: str
    sheets: list[SheetResult]
    statuses: list[MemberStatus]


# --------------------------------------------------------------------------
# Разбор листа
# --------------------------------------------------------------------------


def _value_tuple(col_letter: str, measure: str | None, v: object, multiplier: int = 1) -> tuple:
    """(колонка, показатель, Decimal в единицах листа, исходный текст).

    Пересчёт в рубли выполняется при записи (``_scaled``), когда известна итоговая
    единица листа (она может быть унаследована от другого листа отчёта)."""
    dec = as_decimal(v)
    raw = v if isinstance(v, str) else None
    return (col_letter, measure, dec, raw)


def _scaled(measure: str | None, dec, multiplier: int) -> str | None:
    """В рубли переводятся денежные показатели и нераспознанные колонки;
    проценты и количества — нет."""
    if dec is None:
        return None
    if multiplier != 1 and MEASURE_UNIT.get(measure, "RUB") == "RUB":
        dec = dec * multiplier
    return format(dec, "f")


SECTION_HEADS = [
    (re.compile(r"^(доходы|всего доходов|итого доходов|доходы бюджета)", re.I), "income"),
    (re.compile(r"^(расходы|всего расходов|итого расходов)", re.I), "expense"),
    (re.compile(r"^(дефицит|профицит|превышение|результат исполнения)", re.I), "deficit"),
    # «ИСОЧНИКОВ» — опечатка в годовом отчёте за 2005 г.
    (re.compile(r"^(источник|исочник|всего ист|всего исоч|итого ист)", re.I), "financing"),
]
DEFICIT_NAME = re.compile(r"^(дефицит|профицит|превышение|результат исполнения)", re.I)
KOSGU_SHEET = re.compile(r"косгу|экр\b|экономическ", re.I)


LINE_SECTION = [("010", "income"), ("200", "expense"), ("450", "deficit")]


def _section_by_line(line_code: str | None) -> str | None:
    """Раздел по коду строки 0503117/0507011: 010 — доходы, 200 — расходы,
    450 — результат исполнения, 500–799 — источники."""
    if not line_code or not line_code.isdigit():
        return None
    for code, sec in LINE_SECTION:
        if line_code == code:
            return sec
    if 500 <= int(line_code) <= 799 and len(line_code) == 3:
        return "financing"
    return None


def assign_row_sections(sheet_section: str, rows: list[dict], by_line: bool = False) -> str:
    """Раздел каждой строки. Для сводных листов («Отчет», «Общие показатели», PDF)
    раздел переключается строками-заголовками («ДОХОДЫ», «Расходы федерального бюджета»,
    «ДЕФИЦИТ…», «ИСТОЧНИКИ…»). Строка результата исполнения (код строки 450,
    «Дефицит/профицит») получает раздел ``deficit``. Возвращает уточнённый раздел листа."""
    switching = sheet_section in ("other", "summary")
    current = sheet_section
    seen = set()
    for r in rows:
        name = (r.get("indicator_name") or "").strip()
        if switching:
            for pat, sec in SECTION_HEADS:
                if pat.search(name):
                    current = sec
                    break
            r["section"] = current
        else:
            r["section"] = sheet_section
        if by_line:
            sec = _section_by_line(r.get("line_code"))
            if sec:
                r["section"] = sec
        if sheet_section in ("expense", "summary", "other", "income", "financing") and (
            r.get("line_code") == "450" or (DEFICIT_NAME.search(name) and not r["codes"])
        ):
            r["section"] = "deficit"
        seen.add(r["section"])
    if (switching or by_line) and len(seen & {"income", "expense", "financing", "deficit"}) >= 2:
        return "summary"
    return sheet_section


def finish_rows(section: str, rows: list[dict], flat_vr: bool = False) -> None:
    """row_kind и is_leaf по разделу строки (листы могут содержать несколько разделов).

    ``flat_vr`` — отчёты до 01.01.2012 включительно: коды видов расходов (КВР) не иерархичны."""
    for r in rows:
        r["row_kind"] = row_kind(r["section"], r["codes"], r["is_total_marker"], bool(r["values"]), r["indicator_name"], flat_vr,
                                 r.get("line_code"))
    if not flat_vr:
        mark_natproject_groups([r for r in rows if r["section"] == "expense"])
    i = 0
    while i < len(rows):
        j = i
        while j < len(rows) and rows[j]["section"] == rows[i]["section"]:
            j += 1
        block = rows[i:j]
        for r, leaf in zip(block, compute_leaves(block[0]["section"], block, flat_vr)):
            r["is_leaf"] = leaf
        i = j


GROUP_NAME = re.compile(r"^\s*\d+\.?\s|всего|^(налоговые|неналоговые) доходы\b", re.I)


def codeless_kinds(rows: list[dict]) -> None:
    """Строки без кодов (PDF-сводки, списочные листы): «…всего» — итог; строки
    «1. Налоговые доходы», «Неналоговые доходы» — группы (не листья), за которыми
    следует детализация; остальные — листья. Эвристика, см. docs/database.md."""
    for i, r in enumerate(rows):
        name = r["indicator_name"] or ""
        if re.search(r"всего", name, re.I):
            r["row_kind"], r["is_leaf"] = "total", False
        elif GROUP_NAME.search(name) and i + 1 < len(rows) and rows[i + 1]["section"] == r["section"]:
            r["row_kind"], r["is_leaf"] = "group", False
        else:
            r["row_kind"], r["is_leaf"] = "line", True


def parse_list_sheet(sheet, res: SheetResult, form_code: str) -> None:
    """Запасной разбор листа без табличной шапки (XLS-сводки 2004 г. и т. п.):
    строка с текстом и числами → показатель; строка только с текстом — часть
    наименования (как в PDF-сводках)."""
    rows = []
    pending: list[str] = []
    numeric_cols: Counter = Counter()
    raw = []
    for rnum, row in enumerate(sheet.rows, start=1):
        texts = [as_text(v) for v in row if isinstance(v, str) and as_text(v) and as_decimal(v) is None]
        nums = [(i + 1, v) for i, v in enumerate(row) if not isinstance(v, (str, bool)) and isinstance(v, (int, float))]
        raw.append((rnum, texts, nums))
        for c, _ in nums:
            numeric_cols[c] += 1
    single = len(numeric_cols) == 1
    started = False
    for idx, (rnum, texts, nums) in enumerate(raw):
        texts = [t for t in texts if not re.fullmatch(r"(в\s*т\.?\s*ч\.?:?|тыс\.?\s*руб\.?|\d+\.)", t, re.I)]
        if nums and texts:
            started = True
            name = " ".join(pending + texts)
            pending = []
            rows.append({
                "source_row_number": rnum, "row_order": len(rows) + 1, "indicator_name": name, "line_code": None,
                "codes": {}, "code_raw": None, "is_total_marker": False, "attributes": None,
                "values": [_value_tuple(col_letter(c), "executed" if single else None, v, res.unit_multiplier) for c, v in nums],
            })
        elif texts and started:
            nxt = next((t for _, t, n in raw[idx + 1: idx + 2] if t), [])
            if nxt and nxt[0][:1].islower():
                pending.extend(texts)
            elif rows:
                rows[-1]["indicator_name"] += " " + " ".join(texts)
    if rows:
        res.parser = "list"
        res.columns = [{"source_column": "*", "column_number": None, "header_text": "строки «наименование — сумма» без шапки",
                        "role": "measure", "measure_code": "executed" if single else None}]
        res.section = assign_row_sections("summary", rows)
        finish_rows(res.section, rows)
        codeless_kinds(rows)
        res.sheet_role = "summary"
        res.rows = rows


def parse_sheet(sheet, form_code: str, member: dict, default_unit: tuple[str | None, int] = (None, 1),
                file_date: dt.date | None = None) -> list[SheetResult]:
    """Разбор листа. Обычно лист — одна таблица; если ниже начинается таблица с другой
    шапкой (``split_blocks``), каждая таблица становится отдельной записью report_sheet
    (тот же лист книги, разные ``header_first_row``)."""
    res = SheetResult(
        member_id=member["member_id"],
        member_name=member["member_name"],
        sheet_index=sheet.index,
        sheet_name=sheet.name,
        form_code=form_code,
        nrows=sheet.nrows,
        ncols=sheet.ncols,
    )
    rules = forms.measure_rules_for(form_code)
    layout = detect_layout(sheet, rules)
    res.header_report_date = forms.date_from_header(sheet, max(14, (layout.header_rows[0] if layout else 0) + 1))
    unit_raw, mult, conflict = forms.detect_unit_ex(sheet, layout.header_rows[1] if layout else None)
    if conflict:
        res.flags.append("unit_okei_conflict")
    if unit_raw:
        res.unit_raw, res.unit_multiplier, res.unit_source = unit_raw, mult, "sheet"
    elif default_unit[0]:
        res.unit_raw, res.unit_multiplier, res.unit_source = default_unit[0], default_unit[1], "workbook"
    else:
        res.unit_raw, res.unit_multiplier, res.unit_source = None, 1, "assumed"
    if layout is None:
        res.parser = "no_layout"
        res.section = forms.sheet_section(form_code, sheet.name, sheet.text_head(10))
        parse_list_sheet(sheet, res, form_code)
        return [res]
    blocks = split_blocks(sheet, layout, rules)
    out = []
    for i, block in enumerate(blocks):
        r = res if i == 0 else SheetResult(
            member_id=res.member_id, member_name=res.member_name, sheet_index=res.sheet_index, sheet_name=res.sheet_name,
            form_code=form_code, unit_raw=res.unit_raw, unit_multiplier=res.unit_multiplier, unit_source=res.unit_source,
            flags=list(res.flags), nrows=res.nrows, ncols=res.ncols, header_report_date=res.header_report_date,
        )
        _parse_table(sheet, block, r, form_code, file_date)
        out.append(r)
    return out


def _parse_table(sheet, layout, res: SheetResult, form_code: str, file_date: dt.date | None) -> None:
    """Строки и значения одной таблицы листа по найденному макету."""
    res.header_first_row, res.header_last_row = layout.header_rows
    res.numbering_row = layout.numbering_row
    res.data_first_row = layout.data_start
    res.title = forms.sheet_title(sheet, layout.header_rows[0])
    res.section = forms.sheet_section(form_code, sheet.name, res.title)
    measures = layout.measures
    if form_code == "operational" and len(measures) == 1 and measures[0].measure is None:
        measures[0].measure = "executed"  # единственная графа оперативного отчёта — кассовое исполнение
    res.columns = [
        {"source_column": c.letter, "column_number": c.number, "header_text": c.header, "role": c.role, "measure_code": c.measure}
        for c in layout.columns
    ]
    three = "kosgu_code" if KOSGU_SHEET.search(sheet.name + " " + (res.title or "")) else "admin_code"
    parsed = iter_rows(sheet, layout)
    widths = code_width_profile(parsed)
    rows = []
    for order, pr in enumerate(parsed, start=1):
        codes = resolve_codes(pr.codes, widths, three, res.section)
        values = [_value_tuple(c.letter, c.measure, v, res.unit_multiplier) for c, v in pr.values]
        rows.append(
            {
                "source_row_number": pr.source_row_number,
                "row_order": order,
                "indicator_name": pr.indicator_name or (" ".join(pr.attributes.values()) if pr.attributes else None),
                "line_code": pr.line_code,
                "codes": codes,
                "code_raw": pr.code_raw,
                "is_total_marker": pr.is_total_marker,
                "attributes": json.dumps(pr.attributes, ensure_ascii=False) if pr.attributes else None,
                "values": values,
            }
        )
    # «Свод по КОСГУ»: доходы, расходы и источники одним листом — раздел строки по коду строки
    # (в оперативных отчётах 2015 г. лист «КОСГУ» тоже содержит строки 010, 200, 500–720)
    by_line = bool(KOSGU_SHEET.search(sheet.name)) and form_code in ("0503117", "0507011", "legacy", "operational")
    res.section = assign_row_sections(res.section, rows, by_line)
    # Новые виды расходов (иерархичные: 100 → 120 → 121) — с бюджета 2012 г.; в отчётах
    # за 2011 г. (до 01.01.2012 включительно) ещё старый плоский перечень КВР (001, 012, 014 …)
    flat_vr = bool(file_date and file_date <= dt.date(2012, 1, 1))
    finish_rows(res.section, rows, flat_vr)
    code_keys = {k for r in rows for k, v in r["codes"].items() if not (k == "admin_code" and v.strip("0") == "")}
    first_code = next((c.role for c in layout.code_columns if c.role != "code"), None)
    res.sheet_role = forms.sheet_role(res.section, sheet.name, res.title or "", code_keys, first_code)
    # Лист без единого значения (заглушки «6», «6_old», пустые формы) — данных не пишем.
    if not any(r["values"] for r in rows):
        res.parser = "empty"
        rows = []
    res.rows = rows


def parse_pdf_member(member: dict, publication_type: str) -> SheetResult:
    from .legacy_pdf import parse_pdf

    title, unit, items = parse_pdf(ROOT / member["local_path"])
    mult = {"тыс. руб.": 1000, "млн руб.": 1_000_000, "млрд руб.": 1_000_000_000}.get(unit or "", 1)
    res = SheetResult(
        member_id=member["member_id"],
        member_name=member["member_name"],
        sheet_index=0,
        sheet_name="pdf",
        form_code="legacy_pdf",
        section="summary",
        sheet_role="summary",
        title=title,
        unit_raw=unit,
        unit_multiplier=mult,
        parser="pdf",
        nrows=len(items),
        ncols=2,
    )
    m = forms.DATE_TEXT.search(title) or None
    if m and int(m.group(1)) == 1:
        res.header_report_date = dt.date(int(m.group(3)), forms.RU_MONTHS_GEN[m.group(2).lower()], 1)
    else:
        mm = __import__("re").search(r"на\s+0?1\s+(\S+)\s+(\d{4})", title)
        if mm and mm.group(1).lower() in forms.RU_MONTHS_GEN:
            res.header_report_date = dt.date(int(mm.group(2)), forms.RU_MONTHS_GEN[mm.group(1).lower()], 1)
    res.columns = [
        {"source_column": "A", "column_number": "1", "header_text": "наименование показателя", "role": "name", "measure_code": None},
        {"source_column": "B", "column_number": "2", "header_text": "исполнено", "role": "measure", "measure_code": "executed"},
    ]
    rows = []
    for it in items:
        kind = "total" if it.is_total else "line"  # уточняется codeless_kinds()
        rows.append(
            {
                "source_row_number": it.order,
                "row_order": it.order,
                "indicator_name": it.name,
                "line_code": None,
                "codes": {},
                "code_raw": None,
                "is_total_marker": False,
                "section": it.section,
                "row_kind": kind,
                "is_leaf": not it.is_total,
                "attributes": json.dumps({"section": it.section, "page": it.page, "line": it.line_no}, ensure_ascii=False),
                "values": [_value_tuple("B", "executed", it.value_raw, mult)],
            }
        )
    codeless_kinds(rows)
    res.rows = rows
    return res


def parse_file(args: tuple[dict, list[dict]]) -> FileResult:
    """Разбор одного архива (выполняется в рабочем процессе)."""
    from .workbook import open_workbook

    warnings.filterwarnings("ignore")
    file_row, members = args
    file_year = (forms.date_from_name(file_row["file_path"]) or dt.date(1900, 1, 1)).year
    sheets: list[SheetResult] = []
    statuses: list[MemberStatus] = []
    for m in members:
        fmt = m["detected_format"]
        try:
            if fmt == "pdf":
                sheets.append(parse_pdf_member(m, file_row["publication_type"]))
                statuses.append(MemberStatus(m["member_id"], "parsed"))
                continue
            if fmt not in WORKBOOK_FORMATS:
                statuses.append(MemberStatus(m["member_id"], "skipped", f"format {fmt}"))
                continue
            wb = open_workbook(ROOT / m["local_path"], fmt)
            form_code = forms.detect_form(m["member_name"], wb.sheets, file_row["publication_type"], file_year)
            visible = [sh for sh in wb.sheets if not (sh.hidden or forms.SERVICE_SHEETS.match(sh.name.strip()) or sh.nrows == 0)]
            # Единица измерения указывается в титуле первого листа; остальные листы её наследуют.
            default_unit = next((u for u in (forms.detect_unit(sh) for sh in visible) if u[0]), (None, 1))
            n = 0
            for sh in visible:
                sheets.extend(parse_sheet(sh, form_code, m, default_unit, forms.date_from_name(file_row["file_path"])))
                n += 1
            statuses.append(MemberStatus(m["member_id"], "parsed", f"{n} sheets"))
        except Exception as exc:  # noqa: BLE001 — ошибка одной книги не должна останавливать сборку
            statuses.append(MemberStatus(m["member_id"], "error", f"{type(exc).__name__}: {exc}"[:500]))
    return FileResult(file_row["file_id"], sheets, statuses)


# --------------------------------------------------------------------------
# Загрузка в DuckDB
# --------------------------------------------------------------------------


def _read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _nz(v):
    return v if v not in ("", None) else None


def init_db(con: duckdb.DuckDBPyConnection) -> None:
    con.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
    con.executemany("INSERT INTO publication_type VALUES (?, ?, ?, ?)", reference.PUBLICATION_TYPES)
    con.executemany("INSERT INTO form VALUES (?, ?, ?, ?)", reference.FORMS)
    con.executemany("INSERT INTO sheet_role VALUES (?, ?, ?, ?)", reference.SHEET_ROLES)
    con.executemany("INSERT INTO measure VALUES (?, ?, ?, ?)", reference.MEASURES)


def load_registries(con, files: list[dict], cards: list[dict], members: list[dict]) -> None:
    con.executemany(
        "INSERT INTO source_file VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (f["file_id"], f["publication_type"], f["file_path"], f["url"], f["local_path"],
             _nz(f["size_bytes"]), _nz(f["sha256"]), _nz(f["http_status"]), _nz(f["downloaded_at"]))
            for f in files
        ],
    )
    from .download import file_id_for

    con.executemany(
        "INSERT INTO catalog_card VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (i, c["publication_type"], int(c["filter_year"]), int(c["page"]), int(c["position"]), c["card_title"],
             forms.date_from_card_title(c["card_title"]), file_id_for(c["file_path"]), c["published_at_raw"],
             _nz(c["published_at"]), _nz(c["retrieved_at"]))
            for i, c in enumerate(cards, start=1)
        ],
    )
    con.executemany(
        "INSERT INTO workbook VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
        [
            (m["member_id"], m["file_id"], _nz(m["parent_member_id"]), m["member_name"], m["member_name_raw"],
             m["name_encoding"], m["detected_format"], _nz(m["size_bytes"]), m["sha256"], _nz(m["zip_datetime"]), m["local_path"])
            for m in members
        ],
    )


@dataclass
class Counters:
    report_id: int = 0
    sheet_id: int = 0
    row_id: int = 0
    # справочник наименований: текст → indicator_id (общий для всей сборки)
    indicators: dict = field(default_factory=dict)

    def indicator_id(self, name: str | None, new: list) -> int | None:
        if not name:
            return None
        iid = self.indicators.get(name)
        if iid is None:
            iid = len(self.indicators) + 1
            self.indicators[name] = iid
            new.append((iid, name))
        return iid


def _choose_date(sheets: list[SheetResult], file_row: dict, card: dict | None) -> tuple[dt.date, str, dict, list[str]]:
    header_dates = Counter(s.header_report_date for s in sheets if s.header_report_date)
    header = header_dates.most_common(1)[0][0] if header_dates else None
    member_dates = Counter(d for s in sheets if (d := forms.date_from_name(s.member_name.rsplit("/", 1)[-1])))
    member = member_dates.most_common(1)[0][0] if member_dates else None
    file_date = forms.date_from_name(file_row["file_path"])
    card_date = forms.date_from_card_title(card["card_title"]) if card else None
    flags = []
    candidates = [("header", header), ("member_name", member), ("file_name", file_date), ("card_title", card_date)]
    # Для годовых отчётов дата в шапке иногда указывает год формирования (01.01.Y+1 вместо 01.01.Y);
    # приоритет: шапка → имя книги → имя архива → карточка.
    chosen, source = next(((d, s) for s, d in candidates if d), (None, None))
    if chosen is None:
        raise ValueError("report date not found")
    # Опечатка в шапке: «на 01 ноября 2015 г.» в книге и архиве «на 01.11.2014» (оперативный
    # отчёт; суммы — 2014 г.). Если не меньше двух других источников согласны между собой,
    # а дату шапки не подтверждает ни один, берётся их дата.
    others = Counter(d for s, d in candidates[1:] if d)
    if source == "header" and others and chosen not in others:
        consensus, votes = others.most_common(1)[0]
        if votes >= 2 and votes == sum(others.values()):
            chosen, source = consensus, next(s for s, d in candidates[1:] if d == consensus)
    for s, d in candidates:
        if d and d != chosen:
            flags.append(f"date_mismatch_{s}")
    if len(header_dates) > 1:
        flags.append("header_dates_differ_between_sheets")
    return chosen, source, {"header": header, "member": member, "file": file_date, "card": card_date}, flags


def write_file_result(con, res: FileResult, file_row: dict, card: dict | None, ctr: Counters) -> None:
    for st in res.statuses:
        con.execute("UPDATE workbook SET parse_status = ?, parse_message = ? WHERE member_id = ?", [st.status, st.message, st.member_id])
    by_form: dict[str, list[SheetResult]] = defaultdict(list)
    for s in res.sheets:
        by_form[s.form_code].append(s)
    for form_code, sheets in by_form.items():
        try:
            report_date, source, dates, flags = _choose_date(sheets, file_row, card)
        except ValueError:
            log.warning("no report date for %s %s", file_row["file_path"], form_code)
            continue
        period_year, period_months = forms.period_of(report_date)
        if file_row["publication_type"] == "annual" and report_date.month != 1:
            flags.append("annual_not_january")
        known = Counter((s.unit_raw, s.unit_multiplier) for s in sheets if s.unit_source in ("sheet", "workbook") and s.rows)
        if known:
            (u_raw, u_mult), _ = known.most_common(1)[0]
            for s in sheets:
                if s.unit_source == "assumed":
                    s.unit_raw, s.unit_multiplier, s.unit_source = u_raw, u_mult, "report"
        units = {s.unit_multiplier for s in sheets if s.rows}
        if len(units) > 1:
            flags.append("mixed_units")
        for s in sheets:
            flags.extend(s.flags)
        if period_year <= 1997:
            flags.append("pre_1998_denomination")
        if any(s.unit_source == "assumed" and s.rows for s in sheets):
            flags.append("unit_not_found_assumed_rub")
        if form_code not in KNOWN_FORM_CODES:
            con.execute("INSERT INTO form VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                        [form_code, f"Форма {form_code} (не описана в справочнике)",
                         "Код формы взят из имени файла: " + sheets[0].member_name, None])
        ctr.report_id += 1
        rid = ctr.report_id
        sheet_rows, col_rows, row_rows, val_rows, new_indicators = [], [], [], [], []
        n_rows = 0
        for s in sheets:
            ctr.sheet_id += 1
            sid = ctr.sheet_id
            sheet_rows.append((
                sid, rid, s.member_id, s.sheet_index, s.sheet_name, s.section, s.sheet_role, s.title, s.unit_raw,
                s.unit_multiplier, s.unit_source, s.header_first_row, s.header_last_row, s.numbering_row, s.data_first_row,
                s.nrows, s.ncols, len(s.rows), s.parser, s.header_report_date,
            ))
            for c in s.columns:
                col_rows.append((sid, c["source_column"], c["column_number"], c["header_text"], c["role"], c["measure_code"]))
            for r in s.rows:
                ctr.row_id += 1
                codes = r["codes"]
                row_rows.append((
                    ctr.row_id, rid, sid, r.get("section") or s.section, r["source_row_number"], r["row_order"],
                    ctr.indicator_id(r["indicator_name"], new_indicators), r["line_code"],
                    codes.get("admin_code"), codes.get("classification_code"), codes.get("classification_tail"),
                    codes.get("section_code"), codes.get("target_code"), codes.get("expense_type_code"), codes.get("kosgu_code"),
                    r["code_raw"], r["is_total_marker"], r["row_kind"], r["is_leaf"], r["attributes"],
                ))
                seen_cols = set()
                for col, measure, dec, raw in r["values"]:
                    if col in seen_cols:
                        continue
                    seen_cols.add(col)
                    val_rows.append((ctr.row_id, col, measure, _scaled(measure, dec, s.unit_multiplier), raw))
                n_rows += 1
        published = card.get("published_at") if card else None
        con.execute(
            "INSERT INTO report VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            [rid, file_row["file_id"], file_row["publication_type"], form_code, report_date, period_year, period_months,
             source, dates["header"], dates["member"], dates["file"], dates["card"], _nz(published),
             len(sheets), n_rows, ";".join(sorted(set(flags))) or None],
        )
        con.executemany("INSERT INTO report_sheet VALUES (" + ",".join("?" * 20) + ")", sheet_rows)
        if col_rows:
            con.executemany("INSERT INTO report_column VALUES (?, ?, ?, ?, ?, ?)", col_rows)
        if new_indicators:
            con.executemany("INSERT INTO indicator VALUES (?, ?)", new_indicators)
        _bulk_insert(con, "report_row", row_rows, ROW_COLUMNS)
        _bulk_insert(con, "report_value", val_rows, VALUE_COLUMNS)


ROW_COLUMNS = [
    "row_id", "report_id", "sheet_id", "section", "source_row_number", "row_order", "indicator_id", "line_code",
    "admin_code", "classification_code", "classification_tail", "section_code", "target_code",
    "expense_type_code", "kosgu_code", "code_raw", "is_total_marker", "row_kind", "is_leaf", "attributes",
]
VALUE_COLUMNS = ["row_id", "source_column", "measure_code", "value", "value_raw"]


def _bulk_insert(con, table: str, rows: list[tuple], columns: list[str]) -> None:
    if not rows:
        return
    import pyarrow as pa

    cols = list(zip(*rows))
    arrays = {}
    for name, values in zip(columns, cols):
        arrays[name] = pa.array(list(values))
    tbl = pa.table(arrays)
    con.register("_bulk", tbl)
    if table == "report_value":
        con.execute(
            "INSERT INTO report_value SELECT row_id, source_column, measure_code, CAST(value AS DECIMAL(38,6)), value_raw FROM _bulk"
        )
    else:
        con.execute(f"INSERT INTO {table} SELECT * FROM _bulk")
    con.unregister("_bulk")


INTEGRITY_SQL = """
SELECT 'report_row: дубли row_id' AS проверка,
       (SELECT count(*) - count(DISTINCT row_id) FROM report_row) AS нарушений
UNION ALL SELECT 'report_value: дубли (row_id, source_column)',
       (SELECT count(*) FROM (SELECT row_id, source_column FROM report_value GROUP BY ALL HAVING count(*) > 1))
UNION ALL SELECT 'report_value.row_id нет в report_row',
       (SELECT count(*) FROM report_value v ANTI JOIN report_row r USING (row_id))
UNION ALL SELECT 'report_value.measure_code нет в measure',
       (SELECT count(*) FROM report_value v WHERE measure_code IS NOT NULL
          AND measure_code NOT IN (SELECT measure_code FROM measure))
UNION ALL SELECT 'report_row.report_id нет в report',
       (SELECT count(*) FROM report_row r ANTI JOIN report p USING (report_id))
UNION ALL SELECT 'report_row.sheet_id нет в report_sheet или лист другого отчёта',
       (SELECT count(*) FROM report_row r ANTI JOIN report_sheet s ON s.sheet_id = r.sheet_id AND s.report_id = r.report_id)
UNION ALL SELECT 'report_row.indicator_id нет в indicator',
       (SELECT count(*) FROM report_row r WHERE indicator_id IS NOT NULL
          AND indicator_id NOT IN (SELECT indicator_id FROM indicator))
"""


def integrity_violations(con) -> list[tuple[str, int]]:
    """Логические ключи таблиц фактов: [(проверка, число нарушений)]."""
    return con.execute(INTEGRITY_SQL).fetchall()


def finalize(con) -> None:
    con.execute(
        """
        UPDATE report SET is_latest = q.rn = 1
        FROM (
            SELECT r.report_id,
                   row_number() OVER (PARTITION BY r.publication_type, r.form_code, r.report_date
                                      ORDER BY r.published_at DESC NULLS LAST, r.report_id DESC) AS rn
            FROM report r
        ) q
        WHERE report.report_id = q.report_id
        """
    )
    views = SQL_DIR / "views.sql"
    if views.exists():
        con.execute(views.read_text(encoding="utf-8"))
    # Ограничения PK/FK у таблиц фактов не объявлены (индексы занимали ≈ 0,9 ГБ) —
    # проверяем логические ключи явно.
    for check, n in integrity_violations(con):
        if n:
            log.error("integrity check failed: %s — %s", check, n)


def build_database(db_path: Path = DB_PATH, workers: int | None = None, limit: int | None = None) -> None:
    files = [f for f in _read_csv(FILES_CSV) if f.get("sha256")]
    cards = _read_csv(CATALOG_CSV)
    members = _read_csv(MEMBERS_CSV)
    by_file: dict[str, list[dict]] = defaultdict(list)
    for m in members:
        by_file[m["file_id"]].append(m)
    from .download import file_id_for

    card_by_file: dict[str, dict] = {}
    for c in cards:
        card_by_file.setdefault(file_id_for(c["file_path"]), c)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".tmp.duckdb")
    if tmp.exists():
        tmp.unlink()
    con = duckdb.connect(str(tmp))
    init_db(con)
    load_registries(con, files, cards, members)

    todo = files[:limit] if limit else files
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    ctr = Counters()
    file_by_id = {f["file_id"]: f for f in files}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        tasks = [(f, sorted(by_file.get(f["file_id"], []), key=lambda m: m["member_id"])) for f in todo]
        for i, res in enumerate(pool.map(parse_file, tasks, chunksize=1), start=1):
            con.execute("BEGIN")
            write_file_result(con, res, file_by_id[res.file_id], card_by_file.get(res.file_id), ctr)
            con.execute("COMMIT")
            if i % 25 == 0 or i == len(tasks):
                log.info("built %s/%s files: %s reports, %s rows", i, len(tasks), ctr.report_id, ctr.row_id)
    finalize(con)
    con.execute("CHECKPOINT")
    con.close()
    tmp.replace(db_path)
    wal = tmp.with_suffix(".duckdb.wal")
    if wal.exists():
        wal.unlink()
    log.info("database written to %s", db_path)


EXPORT_TABLES = [
    "publication_type", "form", "sheet_role", "measure", "source_file", "catalog_card", "workbook",
    "report", "report_sheet", "report_column", "indicator", "report_row", "report_value",
]


def export_parquet(db_path: Path = DB_PATH, out_dir: Path = EXPORT_DIR) -> None:
    """Выгрузка всех таблиц в Parquet (zstd) — переносимая копия БД для репозитория."""
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path), read_only=True)
    for t in EXPORT_TABLES:
        target = out_dir / f"{t}.parquet"
        order = {"report_row": " ORDER BY row_id", "report_value": " ORDER BY row_id, source_column"}.get(t, "")
        con.execute(f"COPY (SELECT * FROM {t}{order}) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 500000)")
        log.info("exported %s", target.relative_to(ROOT))
    con.close()


def _decimal(v) -> Decimal | None:  # pragma: no cover — вспомогательная для отладки
    return as_decimal(v)


__all__ = ["build_database", "export_parquet", "parse_file", "raw_text"]
