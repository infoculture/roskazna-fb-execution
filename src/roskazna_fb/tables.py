"""Универсальный разбор табличной части печатной формы.

Печатные формы Казначейства за 1997–2026 годы различаются макетом, но почти все
таблицы устроены одинаково:

    [титул: название формы, дата, единицы]
    [шапка: 1–6 строк, объединённые ячейки]
    [строка нумерации граф: 1 | 2 | 3 | … ]
    [данные: итоги, разделы, детализация; на печатных разрывах — повтор шапки]

Алгоритм:

1. Найти строку нумерации граф — первые непустые значения образуют
   последовательность 1, 2, 3, … (не меньше трёх). Если её нет — найти строку
   с «Наименование показателя» и считать шапкой её и непустые строки ниже до
   первой строки с данными.
2. Для каждой колонки собрать текст шапки (снизу вверх до пустой строки).
   Колонка без номера в строке нумерации — продолжение предыдущей графы
   (типичный случай: код дохода в двух колонках «глава» + «хвост»).
3. Назначить роль колонке по ключевым словам шапки (``classify_header``):
   наименование, код строки, сегменты кода (глава, Рз/Пр, ЦСР, ВР, КОСГУ),
   показатели (``measure_rules``).
4. Кодовые колонки уточняются по ширине значений в данных (3, 4, 7/10, 17, 20 знаков).
5. Строки данных: пропускаются пустые, «в том числе:», повторы шапки и строки
   нумерации; маркеры x/х в кодовых колонках фиксируются как признак итога.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .values import as_code, as_decimal, as_text, is_marker, raw_text
from .workbook import Sheet, is_date

CODE_ROLES = ("admin_code", "section_code", "target_code", "expense_type_code", "kosgu_code", "code")


def col_letter(col: int) -> str:
    s = ""
    while col:
        col, rem = divmod(col - 1, 26)
        s = chr(65 + rem) + s
    return s


def norm_header(text: str) -> str:
    t = (text or "").replace("\xad", "").replace(" ", " ")
    t = t.lower().replace("ё", "е")
    # Переносы внутри слов в печатных шапках: «распо-ряди-теля», «стро-\nки».
    # Текст шапки нужен только для сопоставления, поэтому дефисы между буквами убираются.
    t = re.sub(r"(?<=[а-я])-\s*(?=[а-я])", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


# --------------------------------------------------------------------------
# Правила распознавания показателей (measures) по тексту шапки.
# Порядок важен: первое совпадение побеждает.
# --------------------------------------------------------------------------

DEFAULT_MEASURE_RULES: list[tuple[str, str]] = [
    (r"отклонени", "deviation"),
    (r"процент|%|в процентах", "execution_pct"),
    (r"неисполнен", "unexecuted_assignments"),
    (r"исполнен|кассов", "executed"),
    (r"роспис.*(с учетом изменени|уточнен)|(с учетом изменени|уточнен).*роспис", "approved_schedule"),
    (r"роспис", "approved_schedule_initial"),
    (r"закон", "approved_law"),
    (r"утвержденные бюджетные назначения|утвержденные назначения|бюджетные назначения", "approved_assignments"),
    (r"утвержден|план", "approved_law"),
]

# Допустимый код классификации: буквы/цифры (в ЦСР бывают латинские и кириллические буквы).
VALID_CODE_CHARS = re.compile(r"^[0-9A-Za-zА-Яа-я]{1,25}$")


class _ValidCode:
    """Код: буквы/цифры, не короче 1 знака, цифр — не меньше половины
    (ЦСР «012015111F», «152Э273220», КОСГУ «12K» — да; «30января» — нет)."""

    @staticmethod
    def match(code: str) -> bool:
        if not VALID_CODE_CHARS.match(code):
            return False
        digits = sum(ch.isdigit() for ch in code)
        return digits > 0 and digits * 2 >= len(code)


VALID_CODE = _ValidCode()


@dataclass
class Column:
    col: int                 # физическая колонка (1-based)
    number: str | None       # номер графы в строке нумерации
    header: str              # нормализованный текст шапки
    role: str = "ignore"     # name | line_code | <code role> | measure | ignore
    measure: str | None = None
    group: int = 0           # индекс графы (колонки-продолжения делят группу)

    @property
    def letter(self) -> str:
        return col_letter(self.col)


@dataclass
class Layout:
    header_rows: tuple[int, int]
    numbering_row: int | None
    data_start: int
    columns: list[Column] = field(default_factory=list)
    data_end: int | None = None  # последняя строка блока (None — до конца листа)

    def by_role(self, role: str) -> list[Column]:
        return [c for c in self.columns if c.role == role]

    @property
    def measures(self) -> list[Column]:
        return [c for c in self.columns if c.role == "measure"]

    @property
    def code_columns(self) -> list[Column]:
        return [c for c in self.columns if c.role in CODE_ROLES]


@dataclass
class ParsedRow:
    source_row_number: int
    indicator_name: str | None
    line_code: str | None
    codes: dict[str, str]            # роль → значение
    code_raw: str | None
    is_total_marker: bool
    values: list[tuple[Column, object]]   # (колонка, исходное значение)
    attributes: dict[str, str] = field(default_factory=dict)  # текстовые колонки (НПА, № п/п)


def _as_int_token(v: object) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if float(v).is_integer() else None
    if isinstance(v, str):
        t = v.strip().rstrip(".")
        if re.fullmatch(r"\d{1,2}", t):
            return int(t)
        if re.fullmatch(r"\d{1,2}\.0", t):
            return int(float(t))
    return None


def _numbering_seq(nums: list[int | None]) -> bool:
    """1, 2, 3, … — допускаются пропуски номеров до 3 подряд (графа объединена с соседней)."""
    if len(nums) < 3 or any(n is None for n in nums) or nums[0] != 1:
        return False
    return all(0 < b - a <= 4 for a, b in zip(nums, nums[1:])) and nums[-1] <= 40


def find_numbering_row(sheet: Sheet, start: int = 1, max_scan: int = 120) -> int | None:
    """Строка вида 1 | 2 | 3 | … начиная с первых двух колонок."""
    last = min(sheet.nrows, start + max_scan)
    for r in range(start, last + 1):
        row = sheet.rows[r - 1]
        cells = [(i + 1, v) for i, v in enumerate(row) if v not in (None, "")]
        if len(cells) < 3 or cells[0][0] > 2:
            continue
        if _numbering_seq([_as_int_token(v) for _, v in cells]):
            return r
    return None


def is_numbering_like(row: list[object]) -> bool:
    # быстрый отсев: строка нумерации начинается с «1» в первой или второй колонке
    first = next((v for v in row[:2] if v not in (None, "")), None)
    if first is None or _as_int_token(first) != 1:
        return False
    cells = [v for v in row if v not in (None, "")]
    return _numbering_seq([_as_int_token(v) for v in cells])


HEADER_HINT = re.compile(r"наименование|код строки|исполнено|утвержден|код дохода|код расхода|код источника", re.I)


def find_header_by_text(sheet: Sheet, start: int = 1, max_scan: int = 120) -> int | None:
    last = min(sheet.nrows, start + max_scan)
    for r in range(start, last + 1):
        row = sheet.rows[r - 1]
        texts = [norm_header(v) for v in row if isinstance(v, str)]
        if any(t.startswith("наименование показател") or t == "наименование" for t in texts):
            return r
    return None


SEGMENT_PATTERNS = (
    r"\bппп\b|\bгрбс\b|главн\w* распоряд|\bглав[аы]\b",
    r"\bфкр\b|\bрз\b|\bр\s*,\s*пр\b",
    r"\bк?цср\b|целев",
    r"\bк?вр\b|вид\w* расход",
    r"\bкосгу\b|\bэкр\b",
)


def classify_header(h: str, measure_rules: list[tuple[str, str]]) -> tuple[str, str | None]:
    """Роль колонки по тексту шапки."""
    if not h:
        return "ignore", None
    if re.search(r"нормативн|правового\s*\)?\s*акта|распорядительн\w* (акт|документ)|^№\s*п/?п|^номер\s*п/?п|^№$"
                 r"|^(указ|постановление|распоряжение)\b", h):
        return "attribute", None
    if re.search(r"^целевое назначение|^получател", h):
        return "name", None
    if re.search(r"^номер (забалансового )?сч[её]та|^номер счета", h):
        return "code", None
    if "наименован" in h and "код" not in h[:5]:
        return "name", None
    # Короткая шапка «Код строки»; длинная — если над ней в шапку попал заголовок раздела
    # («3. Источники финансирования дефицита … код строки», 0503117 2010–2022 гг.).
    if (re.search(r"код\s*стро|^строки$|^код строки|\bстроки\b", h) and len(h) < 40) or re.search(r"код\s*строки$", h):
        return "line_code", None
    measure_words = re.search(r"исполн|утвержд|назначен|процент|сумм|плановые|ассигнован|роспис", h)
    # Составной код классификации с расшифровкой: «(вид, подвид, КОСГУ)»,
    # «(группа, подгруппа, статья, вид источника, КОСГУ)», без скобок — «вид, подвид, косгу»
    # (0503117 «Доходы с АП» 2012–2015 гг.) — это полный код, а не КОСГУ.
    if not measure_words and re.search(r"классификац|\bкбк\b|код дохода|код расхода|код источника", h) and re.search(
            r"\((главн|вид|групп|администр)|\bвид\w*,\s*подвид", h):
        if re.search(r"^код по бюджетной классификации главного администратора|^код главного администратора", h):
            return "admin_code", None
        return "code", None
    # Шапка, перечисляющая несколько сегментов («Код расхода по ППП, ФКР, КЦСР, КВР»),
    # объединена над несколькими колонками — сегмент определяется по длине значения.
    segment_hits = sum(bool(re.search(p, h)) for p in SEGMENT_PATTERNS)
    if segment_hits >= 2 and not measure_words:
        return "code", None
    # Сегменты кодов
    if re.search(r"\bкосгу\b|экономическ|\bэкр\b|\bкэк\b", h) and not measure_words:
        return "kosgu_code", None
    if re.search(r"\bк?цср\b|целев", h) and not measure_words:
        return "target_code", None
    if re.search(r"\bк?вр\b|вид[а]? расход", h) and not measure_words:
        return "expense_type_code", None
    if re.search(r"\bрз\b|\bр\s*,\s*пр\b|\bрзпр\b|раздел|\bфкр\b", h) and not measure_words:
        return "section_code", None
    if re.search(r"\bппп\b|\bкппп\b|\bгрбс\b", h) and not measure_words:
        return "admin_code", None
    if re.search(r"без указания", h):
        return "code", None
    if re.search(r"^код|\bкод\b|\bкбк\b|классификац", h) and not re.search(r"исполн|утвержд|назначен|процент|плановые", h):
        if re.search(r"главн|распоряд|администратор|ведомств|\bглава\b|\bглавы\b|\bгрбс\b", h) and not re.search(r"код (дохода|расхода|источника)", h):
            return "admin_code", None
        return "code", None
    if re.search(r"^(главн|распоряд|администратор|ведомство|глава|грбс)", h):
        return "admin_code", None
    for pattern, measure in measure_rules:
        if re.search(pattern, h):
            if measure == "executed" and MONTH_FLOW.search(h):
                # «Кассовое исполнение за июль 2011 г.» — исполнение за один месяц, а не
                # нарастающим итогом: показатель не распознаётся (значения сохраняются).
                return "measure", None
            return "measure", measure
    return "ignore", None


# «за июль 2011 г.», «за отчетный месяц»; диапазон «за январь–июнь» — нарастающий итог, не подходит.
MONTH_FLOW = re.compile(
    r"\bза\s+(?:(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*(?![а-я]|\s*[-–—])"
    r"|отчетный месяц|месяц\b)")


def _compose_headers(sheet: Sheet, top: int, bottom: int, ncols: int) -> list[str]:
    """Текст шапки по колонкам. Объединённые ячейки шапки размножаются по своему
    диапазону, чтобы подзаголовок «средства во временном распоряжении» получил
    родителя «на начало года»."""
    grid: dict[tuple[int, int], object] = {}
    for r in range(top, bottom + 1):
        row = sheet.rows[r - 1]
        for c in range(ncols):
            v = row[c] if c < len(row) else None
            if v not in (None, ""):
                grid[(r, c + 1)] = v
    for r1, c1, r2, c2 in sheet.merged:
        if r2 < top or r1 > bottom or c1 > ncols:
            continue
        v = sheet.cell(r1, c1)
        if v in (None, ""):
            continue
        for r in range(max(r1, top), min(r2, bottom) + 1):
            for c in range(c1, min(c2, ncols) + 1):
                grid.setdefault((r, c), v)
    out = []
    for c in range(1, ncols + 1):
        parts: list[str] = []
        for r in range(top, bottom + 1):
            v = grid.get((r, c))
            if v is None:
                continue
            t = str(v)
            if not parts or parts[-1] != t:
                parts.append(t)
        out.append(norm_header(" ".join(parts)))
    return out


def detect_layout(
    sheet: Sheet,
    measure_rules: list[tuple[str, str]] | None = None,
    start: int = 1,
) -> Layout | None:
    measure_rules = measure_rules or DEFAULT_MEASURE_RULES
    num_row = find_numbering_row(sheet, start=start)
    if num_row:
        bottom = num_row - 1
        data_start = num_row + 1
    else:
        hdr = find_header_by_text(sheet, start=start)
        if not hdr:
            return None
        bottom = hdr
        # шапка продолжается, пока строка не похожа на данные
        while bottom + 1 <= sheet.nrows:
            nxt = sheet.rows[bottom]
            if any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in nxt) or not any(v not in (None, "") for v in nxt):
                break
            if bottom - hdr >= 4:
                break
            bottom += 1
        data_start = bottom + 1
    # верх шапки: поднимаемся до пустой строки, не дальше 8 строк
    top = bottom
    while top - 1 >= 1 and bottom - top < 7:
        prev = sheet.rows[top - 2]
        if not any(v not in (None, "") for v in prev):
            break
        # строка-титул над шапкой: единственная ячейка в колонке A («1. Доходы…», «руб.»,
        # «на 1 апреля 2022 года») — не часть шапки
        nonempty = [v for v in prev if v not in (None, "")]
        if len(nonempty) == 1 and prev and prev[0] not in (None, ""):
            break
        # строка с суммами над шапкой (итог раздела, напечатанный до шапки; контрольные
        # суммы) — данные, а не шапка
        if any(_is_amount(v) for v in prev):
            break
        top -= 1
    ncols = max(len(sheet.rows[r - 1]) for r in range(top, min(sheet.nrows, data_start + 50) + 1))
    headers = _compose_headers(sheet, top, bottom, ncols)
    numbers: list[str | None] = [None] * ncols
    if num_row:
        nrow = sheet.rows[num_row - 1]
        for c in range(ncols):
            v = nrow[c] if c < len(nrow) else None
            n = _as_int_token(v)
            numbers[c] = str(n) if n is not None else None

    columns: list[Column] = []
    group = -1
    for c in range(ncols):
        h = headers[c]
        if num_row and numbers[c] is None:
            # продолжение предыдущей графы
            if columns and (columns[-1].role in CODE_ROLES or h):
                prev = columns[-1]
                role, measure = classify_header(h, measure_rules) if h else (prev.role, prev.measure)
                if prev.role in CODE_ROLES and role == "measure" and h and h != prev.header:
                    # графа с суммами без номера в строке нумерации сразу за кодовой
                    # («КОСГУ | Кассовое исполнение на 01.08.2011», 0503117 2011 г.) — отдельный показатель
                    group += 1
                    columns.append(Column(c + 1, None, h, role, measure, group))
                    continue
                if prev.role in CODE_ROLES and role not in CODE_ROLES:
                    role, measure = "code", None
                columns.append(Column(c + 1, None, h or prev.header, role, measure, group))
            continue
        if not num_row and not h:
            continue
        group += 1
        role, measure = classify_header(h, measure_rules)
        columns.append(Column(c + 1, numbers[c], h, role, measure, group))
    if not any(c.role == "name" for c in columns) and columns:
        columns[0].role = "name"
    # Один показатель — одна колонка. Повторы помечаются как нераспознанные
    # (значения сохраняются, но не попадают в витрины), см. report_column.
    seen: set[str] = set()
    for c in columns:
        if c.role == "measure":
            if c.measure in seen:
                c.measure = None
            else:
                seen.add(c.measure)
    return refine_layout(sheet, Layout(header_rows=(top, bottom), numbering_row=num_row, data_start=data_start, columns=columns))


def _is_amount(v: object) -> bool:
    """Денежная сумма в ячейке: дробное число или большое целое (не номер графы и не год);
    число Excel или строка «17 756 788 206 587,03»."""
    if isinstance(v, bool):
        return False
    if isinstance(v, str):
        d = as_decimal(v)
        return d is not None and (abs(d) >= 1_000_000 or d != d.to_integral_value())
    if not isinstance(v, (int, float)):
        return False
    return abs(v) >= 1_000_000 or not float(v).is_integer()


def _looks_like_code(v: object) -> bool:
    if not isinstance(v, str):
        return False
    code = as_code(v)
    if code is None:
        return False
    if is_marker(code):
        return True
    return bool(VALID_CODE.match(code)) and any(ch.isdigit() for ch in code) and 3 <= len(code) <= 20


def _is_number(v: object) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    return isinstance(v, str) and as_decimal(v) is not None and not _looks_like_code(v)


def refine_layout(sheet: Sheet, layout: Layout, sample: int = 400) -> Layout:
    """Уточнение ролей колонок по данным.

    * колонка без роли со строковыми кодами — кодовая (подколонка объединённой шапки);
    * колонка без роли с числами — показатель с нераспознанным кодом (measure=None):
      значения сохраняются, смысл колонки — в report_column.header_text;
    * колонка без роли с текстом или датами — атрибут строки;
    * если колонки наименования нет, текстовая колонка с пустой шапкой становится наименованием.
    """
    end = min(sheet.nrows, layout.data_start + sample)
    has_name = any(c.role == "name" and c.header for c in layout.columns)
    for c in layout.columns:
        if c.role not in ("ignore",) and not (c.role == "name" and not c.header and not has_name):
            continue
        vals = [sheet.cell(r, c.col) for r in range(layout.data_start, end + 1)]
        vals = [v for v in vals if v not in (None, "")]
        if len(vals) < 2:
            continue
        n = len(vals)
        codes = sum(_looks_like_code(v) for v in vals)
        nums = sum(_is_number(v) for v in vals)
        texts = sum(isinstance(v, str) and not _looks_like_code(v) and not _is_number(v) for v in vals)
        dates = sum(is_date(v) for v in vals)
        if codes / n >= 0.6:
            c.role = "code"
        elif nums / n >= 0.6:
            c.role, c.measure = "measure", None
        elif texts / n >= 0.6 and not has_name:
            c.role = "name"
            has_name = True
        elif (texts + dates) / n >= 0.6:
            c.role = "attribute"
    # имя, назначенное по умолчанию первой колонке, но пустое в данных, — снимаем
    names = [c for c in layout.columns if c.role == "name"]
    if len(names) > 1:
        for c in names:
            vals = [sheet.cell(r, c.col) for r in range(layout.data_start, end + 1)]
            if not any(isinstance(v, str) and v.strip() for v in vals):
                c.role = "ignore"
    return layout


def _is_header_repeat(row: list[object], layout: Layout) -> bool:
    """Повтор шапки на печатном разрыве: строка нумерации граф или «Наименование показателя»."""
    if is_numbering_like(row):
        return True
    for v in row[:3]:
        if isinstance(v, str) and len(v) < 120 and v.lstrip().lower().startswith("наименование показател"):
            return True
    return False


def _signature(layout: Layout) -> tuple:
    """Колонки кодов и показателей: по ним таблицы различаются по существу (роли
    наименования, атрибутов и пустых колонок на печатных разрывах могут гулять)."""
    return tuple((c.col, c.role, c.measure) for c in layout.columns if c.role not in ("ignore", "attribute", "name"))


def _has_name_header(sheet: Sheet, layout: Layout) -> bool:
    top, bottom = layout.header_rows
    for r in range(top, bottom + 1):
        for v in sheet.rows[r - 1]:
            if isinstance(v, str) and norm_header(v).startswith("наименование"):
                return True
    return False


def split_blocks(sheet: Sheet, layout: Layout, measure_rules: list[tuple[str, str]] | None = None) -> list[Layout]:
    """Несколько таблиц на одном листе.

    Ниже первой таблицы может начинаться таблица с другой шапкой (0507060 2009–2020 гг.:
    раздел 3.1 «Аналитическая информация» — графы «Код по БК | Сумма» вместо
    «За отчетный период | За аналогичный период»). Новая таблица — это строка нумерации
    граф с настоящей шапкой («Наименование показателя») над ней, макет которой отличается
    от макета предыдущей таблицы. Повторы той же шапки на печатных разрывах блоков не создают.
    """
    blocks = [layout]
    r = layout.data_start
    while r <= sheet.nrows:
        if is_numbering_like(sheet.rows[r - 1]):
            cand = detect_layout(sheet, measure_rules, start=r)
            if (cand is not None and cand.numbering_row == r and cand.header_rows[0] > blocks[-1].data_start
                    and _has_name_header(sheet, cand) and cand.measures and _signature(cand) != _signature(blocks[-1])):
                blocks[-1].data_end = cand.header_rows[0] - 1
                blocks.append(cand)
                r = cand.data_start
                continue
        r += 1
    return blocks


SKIP_NAMES = re.compile(r"^(в том числе|из них|в т\.\s*ч\.|из него|из нее)[:\s]*$", re.I)

# Подвал формы: подписи, даты подписания, исполнитель.
FOOTER_NAMES = re.compile(
    r"^(руководитель|главный бухгалтер|зам(\.|еститель)\s+руководителя|начальник управления|"
    r"исполнитель|«\s*_*\s*»|\"\s*_+\s*\"|_{5,}|м\.\s*п\.|ответственный исполнитель)",
    re.I,
)


def iter_rows(sheet: Sheet, layout: Layout, stop_patterns: tuple[str, ...] = ()) -> list[ParsedRow]:
    """Строки данных листа по найденному макету."""
    name_cols = layout.by_role("name")
    line_cols = layout.by_role("line_code")
    code_cols = layout.code_columns
    measure_cols = layout.measures
    attr_cols = layout.by_role("attribute")
    out: list[ParsedRow] = []
    last = min(sheet.nrows, layout.data_end or sheet.nrows)
    for r in range(layout.data_start, last + 1):
        row = sheet.rows[r - 1]
        if not any(v not in (None, "") for v in row):
            continue
        if _is_header_repeat(row, layout):
            continue
        get = lambda c: row[c.col - 1] if c.col - 1 < len(row) else None  # noqa: E731
        name = " ".join(t for t in (as_text(get(c)) for c in name_cols) if t) or None
        if name and stop_patterns and any(re.search(p, name, re.I) for p in stop_patterns):
            break
        line_code = next((as_code(get(c)) for c in line_cols if as_code(get(c))), None)
        codes: dict[str, str] = {}
        raw_parts: list[str] = []
        code_texts: list[str] = []
        marker = False
        for c in code_cols:
            v = get(c)
            code = as_code(v)
            if code is None:
                continue
            if is_marker(code):
                raw_parts.append(str(v).strip())
                marker = True
                continue
            if not VALID_CODE.match(code):
                # текст в кодовой колонке («ИТОГО РАСХОДОВ», «Расходы федерального бюджета»)
                t = as_text(v)
                if t and re.search(r"[А-Яа-яA-Za-z]{3,}", t):
                    code_texts.append(t)
                continue
            raw_parts.append(str(v).strip())
            key = c.role if c.role != "code" else f"code#{c.col}"
            codes[key] = code
        if code_texts:
            name = " ".join(code_texts + ([name] if name else []))
        if line_code and is_marker(line_code):
            line_code = None
        values = []
        for c in measure_cols:
            v = get(c)
            if v in (None, ""):
                continue
            if as_decimal(v) is not None:
                values.append((c, v))
            elif c.measure == "execution_pct" and isinstance(v, str) and not is_marker(as_code(v)):
                values.append((c, v))  # «в 1,7 раза», «>200» — сохраняем исходный текст
        attributes = {(c.header[:60] or c.letter): t for c in attr_cols if (t := as_text(get(c)))}
        if not values and not codes and (not name or SKIP_NAMES.match(name)):
            continue
        if not values and not codes and name and FOOTER_NAMES.match(name):
            break
        out.append(
            ParsedRow(
                source_row_number=r,
                indicator_name=name,
                line_code=line_code,
                codes=codes,
                code_raw=" | ".join(raw_parts) if raw_parts else None,
                is_total_marker=marker,
                values=values,
                attributes=attributes,
            )
        )
    # Хвост из строк без значений и кодов — подвал/примечания.
    while out and not out[-1].values and not out[-1].codes:
        out.pop()
    return out


# --------------------------------------------------------------------------
# Уточнение кодов по ширине значений
# --------------------------------------------------------------------------


def code_width_profile(rows: list[ParsedRow]) -> dict[str, int]:
    """Модальная длина значений для каждой кодовой колонки (ключи codes)."""
    widths: dict[str, Counter] = {}
    for pr in rows:
        for k, v in pr.codes.items():
            widths.setdefault(k, Counter())[len(v)] += 1
    return {k: c.most_common(1)[0][0] for k, c in widths.items()}


def resolve_codes(codes: dict[str, str], widths: dict[str, int], three_digit_role: str = "admin_code",
                  section: str | None = None) -> dict[str, str]:
    """Превращает сырые кодовые колонки в именованные сегменты.

    Сегмент нераспознанной («code») колонки определяется по длине значения:
    20+ знаков — полный код, 15–19 — код без главы (17), 4 — Рз/Пр, 7/10 — ЦСР,
    3 — глава (или КОСГУ на листах «Расходы КОСГУ»: ``three_digit_role``).
    Длина значения важнее модальной длины колонки: в сводных листах 2005 г.
    в одной колонке подряд идут 17-значные коды доходов и 4-значные коды ФКР.

    Возвращает словарь с ключами admin_code, classification_tail,
    classification_code, section_code, target_code, expense_type_code, kosgu_code.
    """
    out: dict[str, str] = {}
    generic: list[tuple[str, str]] = []
    if section in ("income", "financing"):
        joined = _join_income_code(codes)
        if joined is not None:
            return joined
    for k, v in codes.items():
        if k.startswith("code#"):
            generic.append((k, v))
        elif len(v) >= 15:
            # Сегмент не бывает длиннее 10 знаков: это полный код (17/20), даже если
            # шапка упоминает КОСГУ или вид источника.
            generic.append((f"code#{900 + len(generic)}", v))
        else:
            out[k] = v
    generic.sort(key=lambda t: int(t[0].split("#")[1]))
    for _k, v in generic:
        compact = v.replace(" ", "")
        n = len(compact)
        if n >= 20:
            out["classification_code"] = compact
        elif n >= 15:
            out["classification_tail"] = compact
        elif n == 3:
            # 3-значные значения в общей графе кода по порядку: глава (или КОСГУ
            # на листах «Расходы КОСГУ») → вид расходов → КОСГУ
            for role in (three_digit_role, "expense_type_code", "kosgu_code"):
                if role not in out:
                    out[role] = compact
                    break
            else:
                out.setdefault("classification_code", compact)
        elif n == 4 and "section_code" not in out:
            out["section_code"] = compact
        elif n in (7, 10) and "target_code" not in out:
            out["target_code"] = compact
        else:
            out.setdefault("classification_code", compact)
    if out.get("admin_code", "").isdigit() and len(out["admin_code"]) < 3:
        out["admin_code"] = out["admin_code"].zfill(3)
    if out.get("section_code", "").isdigit() and len(out["section_code"]) == 2:
        out["section_code"] += "00"  # раздел ФКР 2005–2008 гг. («01» → «0100»)
    if "classification_code" not in out and "classification_tail" in out:
        admin = out.get("admin_code")
        if admin and len(admin) == 3:
            out["classification_code"] = admin + out["classification_tail"]
    if "classification_code" not in out and out.get("section_code") and out.get("target_code") and out.get("expense_type_code"):
        out["classification_code"] = (out.get("admin_code") or "") + out["section_code"] + out["target_code"] + out["expense_type_code"]
    return out


def _join_income_code(codes: dict[str, str]) -> dict[str, str] | None:
    """Код дохода/источника, разбитый на несколько колонок одной графы.

    В 2011–2013 гг. 17-значный код печатался фрагментами «100 | 00000 | 00 | 0000 | 000»,
    в 0503117 — «глава | 17 знаков». Фрагменты склеиваются по порядку колонок:
    20 знаков → глава + код без главы, 17 → код без главы, 3 → глава.
    Возвращает None, если склейка не даёт кода известной длины.
    """
    pieces = [v.replace(" ", "") for k, v in sorted(
        ((k, v) for k, v in codes.items() if k.startswith("code#")), key=lambda t: int(t[0].split("#")[1]))]
    admin = codes.get("admin_code")
    if admin and admin.isdigit() and len(admin) < 3:
        admin = admin.zfill(3)
    if not pieces:
        return {"admin_code": admin} if admin else None
    joined = "".join(pieces)
    out: dict[str, str] = {k: v for k, v in codes.items() if not k.startswith("code#") and k != "admin_code"}
    kosgu = out.pop("kosgu_code", None)
    if kosgu and len(joined) + len(kosgu) in (17, 20):
        # последний фрагмент графы распознан по подзаголовку «КОСГУ» отдельно
        joined += kosgu
        pieces = pieces + [kosgu]
        out_k = True
    else:
        out_k = False
    rest = "".join(pieces[1:])
    if len(joined) == 20 and not admin:
        out.update(admin_code=joined[:3], classification_tail=joined[3:], classification_code=joined)
    elif len(joined) == 17:
        out["classification_tail"] = joined
        if admin:
            out["admin_code"] = admin
            out["classification_code"] = admin + joined
    elif not admin and len(rest) == 17 and pieces[0].isdigit() and len(pieces[0]) <= 3:
        # глава числом (20.0 → «20») в первой колонке графы
        adm = pieces[0].zfill(3)
        out.update(admin_code=adm, classification_tail=rest, classification_code=adm + rest)
    elif not admin and len(pieces) == 1 and pieces[0].isdigit() and len(pieces[0]) <= 3:
        out["admin_code"] = pieces[0].zfill(3)
    else:
        return None
    if kosgu and not out_k:
        out["kosgu_code"] = kosgu
    return out


def numeric_value(v: object):
    return as_decimal(v)


def value_raw(v: object) -> str | None:
    return raw_text(v)
