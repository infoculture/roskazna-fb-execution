"""Разбор макетов листов: случаи, на которых ошибался прежний разбор."""

import datetime as dt

from roskazna_fb import build
from roskazna_fb.forms import CASHFLOW_RULES
from roskazna_fb.hierarchy import mark_natproject_groups
from roskazna_fb.tables import DEFAULT_MEASURE_RULES, classify_header, detect_layout, split_blocks
from roskazna_fb.workbook import Sheet

MEMBER = {"member_id": "test:0", "member_name": "test.xls"}


def _sheet(name, rows, merged=()):
    return Sheet(name=name, index=1, hidden=False, rows=[list(r) for r in rows], merged=list(merged))


def test_classify_header_cases():
    rules = DEFAULT_MEASURE_RULES
    # «вид, подвид, косгу» без скобок — полный код дохода, а не КОСГУ (0503117 «Доходы с АП» 2012–2015)
    assert classify_header("код дохода по бюджетной классификации вид, подвид, косгу", rules) == ("code", None)
    # в шапку попал заголовок раздела — колонка всё равно «код строки»
    assert classify_header("3. источники финансирования дефицита федерального бюджета 450 код строки", rules)[0] == "line_code"
    # исполнение за один месяц — не нарастающий итог
    assert classify_header("кассовое исполнение за июль 2011г.", rules) == ("measure", None)
    assert classify_header("кассовое исполнение на 01.08.2011", rules) == ("measure", "executed")
    assert classify_header("исполнено за январь-июнь", rules) == ("measure", "executed")


def test_income_code_split_over_five_columns():
    rows = [
        ["Наименование показателя", "Код дохода по бюджетной классификации", None, None, None, None, None, "Исполнено"],
        [None, "главный администратор", "вид, подвид, КОСГУ", None, None, None, None, None],
        [1, 2, 3, None, None, None, None, 4],
        ["Министерство промышленности и торговли", "020", None, None, "X", None, None, 100.0],
        ["НАЛОГОВЫЕ И НЕНАЛОГОВЫЕ ДОХОДЫ", "020", "100", "00000", "00", "0000", "000", 100.0],
        ["Государственная пошлина", "020", "108", "07081", "01", "0000", "110", 100.0],
    ]
    sheet = _sheet("Доходы с АП", rows, merged=[(1, 2, 1, 7), (2, 3, 2, 7)])
    (res,) = build.parse_sheet(sheet, "0503117", MEMBER)
    codes = [r["codes"] for r in res.rows]
    assert codes[0] == {"admin_code": "020"}
    assert codes[1]["classification_code"] == "02010000000000000000"
    assert codes[2]["classification_tail"] == "10807081010000110"
    assert [r["row_kind"] for r in res.rows] == ["admin", "kbk_group", "kbk_subarticle"]
    assert res.sheet_role == "income_by_admin"


def test_measure_column_without_number_after_code_column():
    rows = [
        ["Свод по КОСГУ"],
        [],
        ["Наименование", "строки", "КОСГУ", "Кассовое исполнение на 01.08.2011", "Кассовое исполнение за июль 2011г."],
        [1, 2, 3, None, 5],
        ["ДОХОДЫ ФЕДЕРАЛЬНОГО БЮДЖЕТА - ВСЕГО", "010", None, 6233.8, 927.4],
        ["Налоговые доходы", "010", "110", 3339.0, 501.2],
    ]
    layout = detect_layout(_sheet("КОСГУ", rows))
    by_letter = {c.letter: (c.role, c.measure) for c in layout.columns}
    assert by_letter["C"] == ("kosgu_code", None)
    assert by_letter["D"] == ("measure", "executed")
    assert by_letter["E"] == ("measure", None)


def test_amount_row_above_header_is_not_header():
    rows = [
        [None, None, None, -1083500000000.0, 0.0, -1083500000000.0],
        [None, "3. Источники финансирования дефицита федерального бюджета"],
        ["Результат исполнения федерального бюджета (дефицит / профицит)", "450", None, -2936910907600.0, -169490589189.64, -2767420318410.36],
        ["Наименование показателя", "Код строки", "Код источника финансирования по бюджетной классификации",
         "Утвержденные бюджетные назначения", "Исполнено", "Неисполненные назначения"],
        [1, 2, 3, 4, 5, 6],
        ["ИСТОЧНИКИ ФИНАНСИРОВАНИЯ ДЕФИЦИТА БЮДЖЕТА - ВСЕГО", "500", None, 1853410907600.0, 169490589189.64, 1683920318410.36],
    ]
    layout = detect_layout(_sheet("Источники без АП", rows))
    assert layout.header_rows == (4, 4)
    assert {c.letter: c.role for c in layout.columns}["B"] == "line_code"


def test_second_table_with_other_header_is_separate_block():
    rows = [
        ["Наименование показателя", "Код строки", "Код по КОСГУ", "За отчетный период", "За аналогичный период прошлого финансового года"],
        [1, 2, 3, 4, 5],
        ["Поступления", "010", None, 1000.5, 900.5],
        ["Налоговые доходы", "011", "110", 800.5, 700.5],
        [],
        ["3.1. АНАЛИТИЧЕСКАЯ ИНФОРМАЦИЯ ПО УПРАВЛЕНИЮ ОСТАТКАМИ"],
        ["Наименование показателя", "Код строки", "Код по КОСГУ", "Код по БК", "Сумма"],
        [1, 2, 3, 4, 5],
        ["Изменение остатков средств при управлении остатками", "800", "х", "х", -18.07],
        ["Увеличение финансовых активов", None, "510", "100 01061002010003550", -3557.2],
    ]
    sheet = _sheet("1", rows)
    blocks = split_blocks(sheet, detect_layout(sheet, CASHFLOW_RULES), CASHFLOW_RULES)
    assert [(b.header_rows[0], b.data_end) for b in blocks] == [(1, 6), (7, None)]
    first, second = build.parse_sheet(sheet, "0507060", MEMBER)
    assert first.sheet_role == "cash_inflow" and len(first.rows) == 2
    assert second.sheet_role == "cash_analytics"
    last = second.rows[-1]
    assert last["codes"]["classification_code"] == "10001061002010003550"
    assert [(col, measure) for col, measure, _, _ in last["values"]] == [("E", "amount")]


def test_page_break_header_repeat_is_not_a_block():
    header = ["Наименование показателя", "Код строки", "Исполнено"]
    rows = [header, [1, 2, 3], ["Доходы - всего", "010", 10.5], [], header, [1, 2, 3], ["Налоговые доходы", "010", 5.5]]
    sheet = _sheet("Доходы", rows)
    assert len(split_blocks(sheet, detect_layout(sheet))) == 1


def test_header_date_typo_is_overridden_by_other_sources():
    sheet = build.SheetResult(member_id="m", member_name="Отчет на 01.11.2014 (Оперативный).xlsx", sheet_index=1,
                              sheet_name="Доходы", form_code="operational", header_report_date=dt.date(2015, 11, 1))
    file_row = {"file_path": "storage/Otchet-na-01.11.2014-_operativnyy_.zip"}
    date, source, _, flags = build._choose_date([sheet], file_row, {"card_title": "на 1 ноября 2014"})
    assert (date, source) == (dt.date(2014, 11, 1), "member_name")
    assert "date_mismatch_header" in flags
    # архив назван неверно (2011), шапка и имя книги — 2009: остаётся дата шапки
    sheet.header_report_date = dt.date(2009, 2, 1)
    sheet.member_name = "Отчет на 01.02.2009.xls"
    date, source, _, _ = build._choose_date([sheet], {"file_path": "Otchet-na-01.02.2011.zip"}, {"card_title": "на 1 февраля 2011"})
    assert (date, source) == (dt.date(2009, 2, 1), "header")


def test_natproject_aggregate_groups_are_marked():
    def row(target, vr):
        return {"row_kind": "expense_type_group",
                "codes": {"admin_code": "108", "section_code": "0408", "target_code": target, "expense_type_code": vr}}

    rows = [row("082R3R0000", "200"), row("082R310800", "200"), row("242R6R0000", "400"), row("2440590000", "100")]
    mark_natproject_groups(rows)
    # у «242R6R0000 / 400» нет направлений с той же группой ВР — исполнение не дублируется
    assert [r["row_kind"] for r in rows] == ["expense_type_group_np", "expense_type_group", "expense_type_group", "expense_type_group"]
