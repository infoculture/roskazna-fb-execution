import datetime as dt

from roskazna_fb.fx import annual_averages, parse_dynamic_xml

XML = (
    '<?xml version="1.0" encoding="windows-1251"?>'
    '<ValCurs ID="R01235" DateRange1="30.12.1997" DateRange2="06.01.1998" name="Foreign Currency Market Dynamic">'
    '<Record Date="30.12.1997" Id="R01235"><Nominal>1</Nominal><Value>5960,0000</Value></Record>'
    '<Record Date="06.01.1998" Id="R01235"><Nominal>1</Nominal><Value>5,9630</Value></Record>'
    '<Record Date="01.01.1998" Id="R01235"><Nominal>10</Nominal><Value>59,6000</Value></Record>'
    '</ValCurs>'
).encode("cp1251")


def test_parse_dynamic_xml_sorts_and_applies_nominal():
    assert parse_dynamic_xml(XML) == [
        (dt.date(1997, 12, 30), "5960.0000"),
        (dt.date(1998, 1, 1), "5.960000"),
        (dt.date(1998, 1, 6), "5.9630"),
    ]


def test_annual_average_counts_every_calendar_day():
    records = [(dt.date(2023, 12, 30), "10"), (dt.date(2024, 1, 10), "20")]
    (row,) = annual_averages(records, dt.date(2024, 12, 31), first_year=2024)
    # 1–9 января действует курс 30.12.2023, с 10 января — 20: (9·10 + 357·20) / 366
    assert row["avg_rate"] == round((9 * 10 + 357 * 20) / 366, 4)
    assert row["avg_rate_setting_dates"] == 20.0
    assert (row["days"], row["setting_dates"], row["complete"]) == (366, 1, "true")


def test_annual_average_partial_year():
    records = [(dt.date(2025, 12, 31), "10"), (dt.date(2026, 1, 15), "30")]
    rows = annual_averages(records, dt.date(2026, 1, 31), first_year=2026)
    assert rows == [{"year": 2026, "avg_rate": round((14 * 10 + 17 * 30) / 31, 4), "avg_rate_setting_dates": 30.0,
                     "days": 31, "setting_dates": 1, "complete": "false"}]
