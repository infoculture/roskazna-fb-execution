"""Единый интерфейс чтения XLS (BIFF) и XLSX.

Обе библиотеки сводятся к структуре «лист → список строк → список значений».
Значения не преобразуются: числа остаются float/int, строки — str, пустые — None.
Номера строк и колонок — 1-based, как в Excel.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import openpyxl
import xlrd


@dataclass
class Sheet:
    name: str
    index: int
    hidden: bool
    rows: list[list[object]] = field(default_factory=list)
    # Объединённые ячейки: (row1, col1, row2, col2), 1-based, включительно.
    merged: list[tuple[int, int, int, int]] = field(default_factory=list)

    @property
    def nrows(self) -> int:
        return len(self.rows)

    @property
    def ncols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cell(self, row: int, col: int) -> object:
        """1-based доступ; за пределами диапазона — None."""
        if row < 1 or row > len(self.rows):
            return None
        r = self.rows[row - 1]
        return r[col - 1] if 0 < col <= len(r) else None

    def last_nonempty_row(self) -> int:
        for i in range(len(self.rows), 0, -1):
            if any(v not in (None, "") for v in self.rows[i - 1]):
                return i
        return 0

    def text_head(self, nrows: int = 40) -> str:
        """Склеенный текст первых строк — для поиска кода формы, даты, единиц."""
        parts = []
        for r in self.rows[:nrows]:
            for v in r:
                if isinstance(v, str) and v.strip():
                    parts.append(v.strip())
        return "\n".join(parts)


@dataclass
class Workbook:
    path: Path
    fmt: str
    sheets: list[Sheet]

    def sheet(self, name: str) -> Sheet | None:
        for s in self.sheets:
            if s.name == name:
                return s
        low = name.casefold().strip()
        for s in self.sheets:
            if s.name.casefold().strip() == low:
                return s
        return None

    @property
    def visible_sheets(self) -> list[Sheet]:
        return [s for s in self.sheets if not s.hidden]


def _trim(row: list[object]) -> list[object]:
    end = len(row)
    while end and row[end - 1] in (None, ""):
        end -= 1
    return row[:end]


def _open_xls(path: Path):
    """xlrd с formatting_info (нужен для merged_cells); при ошибке — без него.

    Книги, защищённые от записи стандартным паролем Excel («VelvetSweatshop»),
    xlrd читать не умеет — их предварительно расшифровывает msoffcrypto-tool.
    """
    data = Path(path).read_bytes()
    try:
        return xlrd.open_workbook(file_contents=data, on_demand=True, formatting_info=True)
    except (NotImplementedError, AssertionError, IndexError):
        # Часть старых BIFF-книг не читается с formatting_info — читаем без merged-диапазонов.
        return xlrd.open_workbook(file_contents=data, on_demand=True)
    except xlrd.biffh.XLRDError as exc:
        if "encrypted" not in str(exc).lower():
            raise
        import msoffcrypto

        office = msoffcrypto.OfficeFile(io.BytesIO(data))
        office.load_key(password="VelvetSweatshop")
        out = io.BytesIO()
        office.decrypt(out)
        return xlrd.open_workbook(file_contents=out.getvalue(), on_demand=True, formatting_info=True)


def _read_xls(path: Path) -> list[Sheet]:
    book = _open_xls(path)
    sheets = []
    for idx in range(book.nsheets):
        sh = book.sheet_by_index(idx)
        rows = []
        for r in range(sh.nrows):
            vals = []
            for c, (ctype, value) in enumerate(zip(sh.row_types(r), sh.row_values(r))):
                if ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    vals.append(None)
                elif ctype == xlrd.XL_CELL_ERROR:
                    vals.append(None)
                elif ctype == xlrd.XL_CELL_DATE:
                    try:
                        vals.append(xlrd.xldate.xldate_as_datetime(value, book.datemode))
                    except Exception:
                        vals.append(value)
                elif ctype == xlrd.XL_CELL_BOOLEAN:
                    vals.append(bool(value))
                else:
                    vals.append(value if value != "" else None)
            rows.append(_trim(vals))
        # Убираем пустой хвост листа
        while rows and not rows[-1]:
            rows.pop()
        merged = [(r1 + 1, c1 + 1, r2, c2) for r1, r2, c1, c2 in getattr(sh, "merged_cells", [])]
        sheets.append(Sheet(name=sh.name, index=idx, hidden=bool(sh.visibility), rows=rows, merged=merged))
        book.unload_sheet(idx)
    book.release_resources()
    return sheets


_REF = re.compile(r"([A-Z]+)(\d+)")


def _ref_to_rc(ref: str) -> tuple[int, int]:
    m = _REF.match(ref)
    col = 0
    for ch in m.group(1):
        col = col * 26 + ord(ch) - 64
    return int(m.group(2)), col


def _xlsx_merged(path: Path) -> dict[str, list[tuple[int, int, int, int]]]:
    """Объединённые ячейки по листам из XML (openpyxl read_only их не отдаёт)."""
    out: dict[str, list[tuple[int, int, int, int]]] = {}
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "ignore") if "xl/_rels/workbook.xml.rels" in names else ""
        rid_target = dict(re.findall(r'<Relationship[^>]*Id="([^"]+)"[^>]*Target="([^"]+)"', rels))
        rid_target.update({k: v for v, k in re.findall(r'<Relationship[^>]*Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
        for m in re.finditer(r"<(?:\w+:)?sheet\b([^>]*)/?>", wb):
            attrs = m.group(1)
            name = re.search(r'name="([^"]*)"', attrs)
            rid = re.search(r'r:id="([^"]*)"|\bid="([^"]*)"', attrs)
            if not name or not rid:
                continue
            target = rid_target.get(rid.group(1) or rid.group(2), "")
            target = target.lstrip("/")
            xml_path = target if target.startswith("xl/") else str(PurePosixPath("xl") / target)
            if xml_path not in names:
                continue
            xml = z.read(xml_path)
            tail = xml[xml.rfind(b"<mergeCells"):] if b"<mergeCells" in xml else b""
            ranges = []
            for ref in re.findall(rb'<mergeCell ref="([A-Z]+\d+):([A-Z]+\d+)"', tail):
                r1, c1 = _ref_to_rc(ref[0].decode())
                r2, c2 = _ref_to_rc(ref[1].decode())
                ranges.append((r1, c1, r2, c2))
            import html as _html

            out[_html.unescape(name.group(1))] = ranges
    return out


def _read_xlsx(path: Path) -> list[Sheet]:
    try:
        merged = _xlsx_merged(path)
    except Exception:  # noqa: BLE001 — merged-диапазоны необязательны
        merged = {}
    # Через файловый объект: openpyxl отвергает XLSX с расширением .xls по имени файла.
    book = openpyxl.load_workbook(io.BytesIO(Path(path).read_bytes()), read_only=True, data_only=True)
    sheets = []
    for idx, ws in enumerate(book.worksheets):
        rows = []
        for row in ws.iter_rows(values_only=True):
            vals = []
            for v in row:
                if isinstance(v, str) and v == "":
                    v = None
                vals.append(v)
            rows.append(_trim(vals))
        while rows and not rows[-1]:
            rows.pop()
        sheets.append(Sheet(name=ws.title, index=idx, hidden=ws.sheet_state != "visible", rows=rows, merged=merged.get(ws.title, [])))
    book.close()
    return sheets


def _read_xlsb(path: Path) -> list[Sheet]:
    from pyxlsb import open_workbook as open_xlsb

    sheets = []
    with open_xlsb(str(path)) as book:
        for idx, name in enumerate(book.sheets):
            rows = []
            with book.get_sheet(name) as ws:
                for row in ws.rows(sparse=False):
                    vals = [c.v if c.v != "" else None for c in row]
                    rows.append(_trim(vals))
            while rows and not rows[-1]:
                rows.pop()
            # pyxlsb не сообщает видимость листа; служебные XDO_METADATA помечаем скрытыми.
            sheets.append(Sheet(name=name, index=idx, hidden=name in ("XDO_METADATA", "hide"), rows=rows))
    return sheets


def _convert_with_libreoffice(path: Path) -> Path:
    """Последний запасной путь для повреждённых XLS: конвертация LibreOffice в XLSX.

    Результат кешируется в data/.cache/converted/<sha256 содержимого>.xlsx: кеш не зависит
    от расположения репозитория и используется, даже если LibreOffice не установлен.
    """
    import hashlib
    import shutil
    import subprocess
    import tempfile

    from .config import DATA_DIR

    cache = DATA_DIR / ".cache" / "converted"
    target = cache / (hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16] + ".xlsx")
    if target.exists():
        return target
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError(f"LibreOffice (soffice) not found for fallback conversion (no cached {target.name})")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.xls"
        src.write_bytes(Path(path).read_bytes())
        subprocess.run([soffice, "--headless", "--convert-to", "xlsx", "--outdir", tmp, str(src)],
                       check=True, capture_output=True, timeout=300)
        shutil.move(str(Path(tmp) / "in.xlsx"), target)
    return target


def open_workbook(path: Path, fmt: str | None = None) -> Workbook:
    path = Path(path)
    fmt = fmt or {".xlsx": "xlsx", ".xlsm": "xlsx", ".xlsb": "xlsb"}.get(path.suffix.lower(), "xls")
    if fmt == "xlsx":
        sheets = _read_xlsx(path)
    elif fmt == "xls":
        try:
            sheets = _read_xls(path)
        except (AssertionError, xlrd.biffh.XLRDError, IndexError) as exc:
            if "encrypted" in str(exc).lower():
                raise
            sheets = _read_xlsx(_convert_with_libreoffice(path))
    elif fmt == "xlsb":
        sheets = _read_xlsb(path)
    else:
        raise ValueError(f"Unsupported workbook format {fmt!r} for {path}")
    return Workbook(path=path, fmt=fmt, sheets=sheets)


def is_date(v: object) -> bool:
    return isinstance(v, (dt.date, dt.datetime))
