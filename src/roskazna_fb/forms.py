"""Правила, зависящие от формы: определение формы, даты, единиц, ролей листов и показателей."""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter

from .tables import DEFAULT_MEASURE_RULES, norm_header
from .workbook import Sheet, is_date

KNOWN_FORMS = (
    "0503117", "0507011", "0507012", "0507017", "0507018", "0507019", "0507020",
    "0507024", "0507028", "0507060", "0507062", "0507063", "0503060",
)
FORM_IN_NAME = re.compile(r"(?<!\d)(05\d{5}|07\d{5})(?!\d)")

RU_MONTHS_GEN = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
DATE_TEXT = re.compile(r"на\s+(\d{1,2})\s+(" + "|".join(RU_MONTHS_GEN) + r")\s+(\d{4})", re.I)
DATE_NUM = re.compile(r"(?<![\d.])(0?1)\.(\d{2})\.((?:19|20)\d{2})(?![\d])")
DATE_IN_NAME = re.compile(r"(\d{2})[._ ]?(\d{2})[._ ]?((?:19|20)\d{2})")


# --------------------------------------------------------------------------
# Форма
# --------------------------------------------------------------------------


def form_from_text(text: str) -> str | None:
    m = re.search(r"(?:ОКУД|окуд)\D{0,20}(\d{7})", text)
    if m:
        return m.group(1)
    found = [f for f in FORM_IN_NAME.findall(text) if f in KNOWN_FORMS]
    return Counter(found).most_common(1)[0][0] if found else None


def detect_form(member_name: str, sheets: list[Sheet], publication_type: str, report_year: int | None) -> str:
    """Код формы книги.

    Порядок: код в имени файла → «Форма по ОКУД» в шапке → правила по типу публикации.
    """
    base = member_name.rsplit("/", 1)[-1]
    in_name = [f for f in FORM_IN_NAME.findall(base) if f in KNOWN_FORMS]
    if in_name:
        return in_name[0]
    for sh in sheets:
        if sh.hidden:
            continue
        f = form_from_text(sh.text_head(14))
        if f in KNOWN_FORMS:
            return f
    # Разделы отчёта о резервных фондах за 2008 г. («180/181/182 за 2008 год 07001x0.xls»)
    # без кода ОКУД в шапке — по тексту титула.
    head = " ".join(sh.text_head(6) for sh in sheets if not sh.hidden).lower()
    if publication_type == "annual" and re.search(r"резервн\w* фонд", head):
        return "0507012"
    # Код формы в имени, отсутствующий в справочнике, — отдельная форма;
    # она добавляется в таблицу form при сборке.
    other = FORM_IN_NAME.findall(base)
    if other and publication_type in ("annual", "quarterly"):
        return other[0]
    if publication_type == "operational":
        return "operational"
    if publication_type == "monthly":
        # Ежемесячная отчётность по ф. 0503117 — с 2008 г.; раньше — исторические макеты.
        return "0503117" if (report_year or 0) >= 2008 else "legacy"
    if publication_type in ("annual", "quarterly"):
        low = base.lower()
        if "баланс" in low:
            return "0507019"
        if "финансов" in low and "результат" in low:
            return "0507020"
        if "движени" in low and "денежн" in low:
            return "0507060"
        if "судебн" in low:
            return "0507024"
        return "0507011"
    return "legacy"


# --------------------------------------------------------------------------
# Дата отчёта
# --------------------------------------------------------------------------


def _first_of_month(y: int, m: int) -> dt.date | None:
    try:
        return dt.date(y, m, 1)
    except ValueError:
        return None


def date_from_header(sheet: Sheet, nrows: int = 14) -> dt.date | None:
    """«на 1 января 2026 г.», ячейка «Дата» = 01.01.2026 или дата Excel."""
    rows = sheet.rows[:nrows]
    for r in rows:
        for i, v in enumerate(r):
            if isinstance(v, str) and "дата" == norm_header(v).strip(" :"):
                nxt = next((x for x in r[i + 1:] if x not in (None, "")), None)
                if is_date(nxt):
                    return _first_of_month(nxt.year, nxt.month) if nxt.day == 1 else nxt.date() if isinstance(nxt, dt.datetime) else nxt
                if isinstance(nxt, str):
                    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", nxt)
                    if m and m.group(1) == "01":
                        return _first_of_month(int(m.group(3)), int(m.group(2)))
    text = "\n".join(str(v) for r in rows for v in r if isinstance(v, str))
    m = DATE_TEXT.search(text)
    if m and int(m.group(1)) == 1:
        return _first_of_month(int(m.group(3)), RU_MONTHS_GEN[m.group(2).lower()])
    m = DATE_NUM.search(text)
    if m:
        return _first_of_month(int(m.group(3)), int(m.group(2)))
    return None


def date_from_name(name: str) -> dt.date | None:
    for d, m, y in DATE_IN_NAME.findall(name):
        if d == "01" and 1 <= int(m) <= 12:
            return dt.date(int(y), int(m), 1)
    return None


def date_from_card_title(title: str) -> dt.date | None:
    m = re.search(r"на\s+1\s+(" + "|".join(RU_MONTHS_GEN) + r")\s*(\d{4})?", title or "", re.I)
    if m and m.group(2):
        return dt.date(int(m.group(2)), RU_MONTHS_GEN[m.group(1).lower()], 1)
    m = re.search(r"(\d{4})\s*год", title or "")
    if m:
        return dt.date(int(m.group(1)) + 1, 1, 1)
    return None


def period_of(report_date: dt.date) -> tuple[int, int]:
    """(финансовый год, число месяцев с начала года). Отчёт на 1 января — итоги прошлого года."""
    if report_date.month == 1:
        return report_date.year - 1, 12
    return report_date.year, report_date.month - 1


# --------------------------------------------------------------------------
# Единицы измерения
# --------------------------------------------------------------------------

UNIT_PATTERNS = [
    (re.compile(r"млрд\.?\s*руб", re.I), "млрд руб.", 1_000_000_000),
    (re.compile(r"млн\.?\s*руб", re.I), "млн руб.", 1_000_000),
    (re.compile(r"тыс\.?\s*руб", re.I), "тыс. руб.", 1_000),
    (re.compile(r"(?<![а-я])руб(\.|л|\b)", re.I), "руб.", 1),
]


def detect_unit(sheet: Sheet, header_bottom: int | None = None) -> tuple[str | None, int]:
    """Единица измерения листа по титулу/шапке.

    Приоритет: строка «Единица измерения: …» → код ОКЕИ (383 руб., 384 тыс., 385 млн) →
    отдельная надпись «тыс. руб.»/«руб.» над таблицей. В части книг 2005–2006 гг. ОКЕИ
    указан 383, а «Единица измерения: тыс. руб.» и значения — в тысячах; поэтому текст
    важнее кода (расхождение отмечается флагом ``unit_okei_conflict``, см. ``unit_conflict``).
    """
    label, mult, _conflict = detect_unit_ex(sheet, header_bottom)
    return label, mult


def unit_conflict(sheet: Sheet, header_bottom: int | None = None) -> bool:
    return detect_unit_ex(sheet, header_bottom)[2]


def detect_unit_ex(sheet: Sheet, header_bottom: int | None = None) -> tuple[str | None, int, bool]:
    limit = (header_bottom or 20) + 1
    texts = []
    okei = None
    for r in sheet.rows[:limit]:
        for i, v in enumerate(r):
            if isinstance(v, str):
                texts.append(v)
                if "океи" in v.lower():
                    nxt = next((x for x in r[i + 1:] if x not in (None, "")), None)
                    if nxt is not None:
                        okei = str(nxt).strip().split(".")[0]
    okei_units = {"383": ("руб. (ОКЕИ 383)", 1), "384": ("тыс. руб. (ОКЕИ 384)", 1000), "385": ("млн руб. (ОКЕИ 385)", 1_000_000)}
    joined = "\n".join(texts)
    explicit = None
    m = re.search(r"единиц[аы]\s+измерени[яй][:\s]*([^\n|]{0,30})", joined, re.I)
    if m:
        for pat, label, mult in UNIT_PATTERNS:
            if pat.search(m.group(1)):
                explicit = (label, mult)
                break
    if explicit:
        conflict = okei in okei_units and okei_units[okei][1] != explicit[1]
        return explicit[0], explicit[1], conflict
    if okei in okei_units:
        return okei_units[okei][0], okei_units[okei][1], False
    for pat, label, mult in UNIT_PATTERNS:
        if pat.search(joined):
            return label, mult, False
    return None, 1, False


# --------------------------------------------------------------------------
# Правила показателей для специальных форм
# --------------------------------------------------------------------------

BALANCE_RULES: list[tuple[str, str]] = [
    (r"начал.*(внебюджетн|приносящ)", "opening_extrabudget"),
    (r"начал.*временн", "opening_temp_custody"),
    (r"начал.*бюджетн", "opening_budget_activity"),
    (r"начал.*итого|итого.*начал|^на начало", "opening_total"),
    (r"(конец|конец отчетного|на отчетную).*(внебюджетн|приносящ)", "closing_extrabudget"),
    (r"(конец|на отчетную).*временн", "closing_temp_custody"),
    (r"(конец|на отчетную).*бюджетн", "closing_budget_activity"),
    (r"(конец|на отчетную).*итого|итого.*(конец|отчетную)|^на конец|^на отчетную", "closing_total"),
]

RESULT_RULES: list[tuple[str, str]] = [
    (r"внебюджетн|приносящ", "extrabudget"),
    (r"временн", "temp_custody"),
    (r"бюджетн", "budget_activity"),
    (r"итого|всего", "total"),
    (r"сумма", "total"),
]

COURT_RULES: list[tuple[str, str]] = [
    (r"не\s*исполнен.*(начал)|(начал).*не\s*исполнен|остаток.*начал", "court_opening_unexecuted"),
    (r"не\s*исполнен.*(конец|отчетн)|(конец).*не\s*исполнен|остаток.*конец", "court_closing_unexecuted"),
    (r"уменьш|отмен|отзыв", "court_decreased"),
    (r"принят|поступил", "court_accepted"),
    (r"переоценк|курсов", "court_revaluation"),
    (r"количеств", "doc_count"),
    (r"взысканн", "court_executed"),
    (r"документ.*сумм|^сумма$|неисполненные документы", "doc_amount"),
    (r"исполнен", "court_executed"),
]

CASHFLOW_RULES: list[tuple[str, str]] = [
    (r"аналогичн|прошл|предыдущ", "previous_period"),
    (r"отчетный период|за отчетный|бюджетная деятельность|текущ", "reporting_period"),
    (r"сумма", "amount"),
]

RESERVE_RULES: list[tuple[str, str]] = [
    (r"процент|%", "execution_pct"),
    (r"исполнен|кассов", "executed"),
    (r"роспис", "approved_schedule"),
    (r"акт|распоряжени|постановлени|решени|выделен|предусмотр|указом", "approved_act"),
    (r"бюджетные ассигнования", "approved_schedule"),
]


def measure_rules_for(form_code: str) -> list[tuple[str, str]]:
    return {
        "0507019": BALANCE_RULES,
        "0507020": RESULT_RULES,
        "0507024": COURT_RULES,
        "0507060": CASHFLOW_RULES,
        "0503060": CASHFLOW_RULES,
        "0507012": RESERVE_RULES,
    }.get(form_code, DEFAULT_MEASURE_RULES)


# --------------------------------------------------------------------------
# Раздел (section) листа
# --------------------------------------------------------------------------

def sheet_section(form_code: str, sheet_name: str, title: str) -> str:
    """Предметный раздел листа: income | expense | financing | summary | balance | ... .

    Для специальных форм раздел задан формой; для 0503117/0507011/исторических/оперативных —
    по имени листа и тексту титула.
    """
    fixed = {
        "0507012": "reserve_fund",
        "0507019": "balance",
        "0507020": "financial_results",
        "0507024": "court_decisions",
        "0507060": "cash_flow",
        "0503060": "cash_flow",
        "0507017": "extrabudget",
        "0507018": "extrabudget",
        "0507028": "other",
        "0507062": "other",
        "0507063": "other",
    }
    if form_code in fixed:
        return fixed[form_code]
    n = norm_header(sheet_name)
    t = norm_header(title)
    # Номер листа 0507011: 1.x — доходы, 2.x — расходы, 3.x — источники (в 2005–2008: 3 — результат, 4.x — источники)
    m = re.match(r"^\s*(\d)(?:\.\d+)?", n)
    if re.search(r"источник|\bист\b|ист\.|ист внеш|ист внутр", n):
        return "financing"
    if re.search(r"доход|доклды|\bкд\b|администратор", n):
        return "income"
    if re.search(r"расход|фкр|ведомств|ведомтв|косгу|экр|\(о\)|откр", n):
        return "expense"
    if re.search(r"результат|общие показатели|остатк", n):
        return "summary"
    if re.search(r"движ.*ден", n):
        return "cash_flow"
    if m and form_code == "0507011":
        return {"1": "income", "2": "expense", "3": "financing", "4": "financing"}.get(m.group(1), "other")
    for pat, sec in ((r"источник", "financing"), (r"доход", "income"), (r"расход", "expense"), (r"движени.*денежн", "cash_flow")):
        if re.search(pat, t):
            return sec
    return "other"


def sheet_role(section: str, sheet_name: str, title: str, code_keys: set[str], first_code: str | None = None) -> str:
    """Роль листа внутри раздела — по набору кодов, найденных в данных.

    ``code_keys`` — сегменты кода с содержательными значениями (глава «000» не считается);
    ``first_code`` — роль первой кодовой колонки (порядок колонок отличает
    функциональную структуру «Рз/Пр → ЦСР → ВР» от программной «ЦСР → ВР → Рз/Пр»).
    """
    n = norm_header(sheet_name) + " " + norm_header(title)
    if section == "income":
        return "income_by_admin" if "admin_code" in code_keys else ("income_no_admin" if code_keys else "income")
    if section == "financing":
        if re.search(r"внеш", n):
            return "financing_external"
        if re.search(r"внутр", n):
            return "financing_internal"
        return "financing_by_admin" if "admin_code" in code_keys else ("financing_no_admin" if code_keys else "financing")
    if section == "expense":
        nm = norm_header(sheet_name)
        if "admin_code" in code_keys or re.search(r"ведомств|ведомтв|ведоств|\bвед\b|вед\.", nm):
            return "expense_by_admin"
        if "kosgu_code" in code_keys or re.search(r"косгу|экр", n):
            return "expense_by_kosgu"
        if "target_code" in code_keys and first_code == "target_code":
            return "expense_by_program"
        if "section_code" in code_keys or "target_code" in code_keys:
            return "expense_by_function"
        return "expense_total"
    return {
        "summary": "summary",
        "balance": "balance_off" if re.search(r"справк|забаланс", n) else "balance",
        "financial_results": "financial_results",
        "court_decisions": "court_unexecuted_docs" if ("kosgu_code" in code_keys or re.search(r"справк|косгу", n)) else "court_obligations",
        "cash_flow": _cash_role(n),
        "reserve_fund": "reserve_president" if re.search(r"президент|раздел 1|^1\b", n) else "reserve_government",
        "extrabudget": "extrabudget",
    }.get(section, "other")


def _cash_role(n: str) -> str:
    if re.search(r"аналитическ|3\.1", n):
        return "cash_analytics"
    if re.search(r"выбыт|^2\b|2\.", n):
        return "cash_outflow"
    if re.search(r"изменени.*остатк|^3\b|3\.", n):
        return "cash_balance_change"
    return "cash_inflow"


def sheet_title(sheet: Sheet, header_top: int) -> str:
    """Текст над шапкой таблицы (название раздела)."""
    parts = []
    for r in sheet.rows[: max(0, header_top - 1)]:
        for v in r:
            if isinstance(v, str) and v.strip():
                parts.append(v.strip())
    return " | ".join(parts)[-400:]


SERVICE_SHEETS = re.compile(r"^(xdo_metadata|hide|лист\d+_old|6_old)$", re.I)
