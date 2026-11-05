from decimal import Decimal

from roskazna_fb.values import as_code, as_decimal, as_text, is_marker


def test_as_decimal_numbers_and_strings():
    assert as_decimal(14787403756198.48) == Decimal("14787403756198.48")
    assert as_decimal("37 283 772 222 778,74") == Decimal("37283772222778.74")
    assert as_decimal("37 283,5") == Decimal("37283.5")
    assert as_decimal(1480024.7100000018) == Decimal("1480024.7100000018")
    assert as_decimal(5) == Decimal(5)
    assert as_decimal("-1 234,00") == Decimal("-1234.00")


def test_as_decimal_empty_and_markers():
    assert as_decimal(None) is None
    assert as_decimal("") is None
    assert as_decimal("x") is None
    assert as_decimal("Х") is None
    assert as_decimal("-") is None
    assert as_decimal("в 1,7 раза") is None


def test_as_code_keeps_leading_zeros_and_letters():
    assert as_code(20.0, 3) == "020"
    assert as_code("10101011010000110") == "10101011010000110"
    assert as_code("012015111F") == "012015111F"
    assert as_code("12K") == "12K"
    assert as_code("100 01061002010001550") == "10001061002010001550"
    assert as_code(" х ") == "х"
    assert is_marker(as_code("X"))
    assert not is_marker(as_code("100"))


def test_as_text():
    assert as_text("  НАЛОГОВЫЕ\n И  НЕНАЛОГОВЫЕ ") == "НАЛОГОВЫЕ И НЕНАЛОГОВЫЕ"
    assert as_text(None) is None
    assert as_text(10.0) == "10"


def test_join_split_income_code():
    from roskazna_fb.tables import resolve_codes

    # 2012: глава отдельной графой, код дохода — пятью колонками одной графы
    codes = {"admin_code": "20", "code#3": "108", "code#4": "07000", "code#5": "01", "code#6": "0000", "code#7": "110"}
    out = resolve_codes(codes, {}, section="income")
    assert out == {"admin_code": "020", "classification_tail": "10807000010000110", "classification_code": "02010807000010000110"}
    # 0503117: «глава | 17 знаков» в одной графе
    out = resolve_codes({"code#3": "000", "code#4": "10101011010000110"}, {}, section="income")
    assert out["admin_code"] == "000" and out["classification_tail"] == "10101011010000110"
    # глава числом в общей графе кода
    out = resolve_codes({"code#2": "20", "code#3": "108", "code#4": "07000", "code#5": "01", "code#6": "0000", "code#7": "110"}, {}, section="income")
    assert out["admin_code"] == "020" and out["classification_tail"] == "10807000010000110"
    assert resolve_codes({"code#2": "20"}, {}, section="income") == {"admin_code": "020"}
