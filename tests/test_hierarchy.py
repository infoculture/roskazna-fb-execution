from roskazna_fb.hierarchy import compute_leaves, kbk_level


def _rows(section, codes_list):
    return [{"codes": c, "row_kind": "line"} for c in codes_list]


def test_kbk_level():
    assert kbk_level("10000000000000000") == "kbk_group"
    assert kbk_level("10100000000000000") == "kbk_subgroup"
    assert kbk_level("10101000000000110") == "kbk_article"
    assert kbk_level("10101010000000110") == "kbk_subarticle"
    assert kbk_level("10101011010000110") == "kbk_subarticle"
    assert kbk_level("11208000010000120") == "kbk_article"  # элемент «01» не меняет уровень
    assert kbk_level("10101011011000110") == "kbk_subtype"


def test_income_subtypes_are_leaves():
    rows = _rows("income", [
        {"classification_tail": "11208000010000120"},  # утилизационный сбор — родитель
        {"classification_tail": "11208000011000120"},  # сумма сбора — лист
        {"classification_tail": "11208000011010120"},  # пени — лист
        {"classification_tail": "11208000012000120"},
    ])
    assert compute_leaves("income", rows) == [False, True, True, True]


def test_expense_prefix_rules():
    rows = _rows("expense", [
        {"admin_code": "020", "section_code": "0100"},
        {"admin_code": "020", "section_code": "0108"},
        {"admin_code": "020", "section_code": "0108", "target_code": "1540990000", "expense_type_code": "100"},
        {"admin_code": "020", "section_code": "0108", "target_code": "1540990038", "expense_type_code": "121"},
        {"admin_code": "020", "section_code": "0108", "target_code": "4732092002", "expense_type_code": "621"},
        {"admin_code": "020", "section_code": "0108", "target_code": "4732092062", "expense_type_code": "621"},
        {"admin_code": "020", "section_code": "1000"},
        {"admin_code": "020", "section_code": "1100"},
    ])
    assert compute_leaves("expense", rows) == [False, False, False, True, True, True, True, True]


def test_income_kosgu_interleaved():
    # 11402010010000410 (ОС) и …440 (МЗ); детализация …013… идёт после обоих
    rows = _rows("income", [
        {"classification_tail": "11402000000000000"},
        {"classification_tail": "11402010010000410"},
        {"classification_tail": "11402010010000440"},
        {"classification_tail": "11402013010000410"},
        {"classification_tail": "11402013010000440"},
    ])
    assert compute_leaves("income", rows) == [False, False, False, True, True]


def test_financing_analytic_prefix():
    rows = _rows("financing", [
        {"classification_tail": "01010000000000000"},
        {"classification_tail": "01010000000000700"},  # размещение
        {"classification_tail": "01010000010000710"},  # размещение ГЦБ РФ
        {"classification_tail": "01010000000000800"},  # погашение
        {"classification_tail": "01010000010000810"},
    ])
    assert compute_leaves("financing", rows) == [False, False, True, False, True]


def test_natproject_aggregate_and_flat_vr():
    rows = _rows("expense", [
        {"admin_code": "725", "section_code": "0605", "target_code": "221G3G0000", "expense_type_code": "400"},
        {"admin_code": "725", "section_code": "0605", "target_code": "221G308100", "expense_type_code": "400"},
        {"admin_code": "725", "section_code": "0605", "target_code": "221G308100", "expense_type_code": "414"},
    ])
    assert compute_leaves("expense", rows) == [False, False, True]
    old = _rows("expense", [
        {"admin_code": "021", "section_code": "0108", "target_code": "0300000", "expense_type_code": "120"},
        {"admin_code": "021", "section_code": "0108", "target_code": "0300000", "expense_type_code": "125"},
    ])
    assert compute_leaves("expense", old, flat_vr=True) == [True, True]
    assert compute_leaves("expense", old) == [False, True]


def test_unnamed_row_is_not_total():
    from roskazna_fb.hierarchy import row_kind

    assert row_kind("income", {}, False, True, None) == "unnamed"
    assert row_kind("income", {}, False, True, "ДОХОДЫ БЮДЖЕТА - ВСЕГО") == "total"
