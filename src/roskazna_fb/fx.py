"""Официальный курс доллара США, установленный ЦБ РФ: дневной ряд и среднегодовые курсы.

Источник — XML-сервис ЦБ РФ «Динамика официального курса заданной валюты»
(``XML_dynamic.asp``, доллар США — код ``R01235``). Результат:

* ``data/reference/cbr_usd_rub_daily.csv`` — ``date``, ``rate``: рублей за 1 доллар на дату,
  с которой курс действует, как его публикует ЦБ (с декабря 1996 г., чтобы был известен
  курс на 1 января 1997 г.);
* ``data/reference/cbr_usd_rub_annual.csv`` — среднегодовые курсы.

Среднегодовой курс (``avg_rate``) — среднее по календарным дням: на каждый день года берётся
курс, действующий в этот день, то есть последний установленный на эту дату или раньше (в
выходные действует курс, установленный накануне). Так считаются средние курсы, которые
публикует ЦБ: 85,2466 за 2023 год, 92,5652 за 2024 год. ``avg_rate_setting_dates`` — простое
среднее по датам установления курса, для сравнения.

До 01.01.1998 курс — в неденоминированных рублях (5 960 руб. за доллар на 30.12.1997),
как и суммы отчётов за 1997 год (признак ``pre_1998_denomination``).
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
import xml.etree.ElementTree as ET
from bisect import bisect_right
from pathlib import Path

from .config import FX_ANNUAL_CSV, FX_DAILY_CSV
from .http import get_with_retry, make_session

log = logging.getLogger(__name__)

CBR_DYNAMIC_URL = "https://www.cbr.ru/scripts/XML_dynamic.asp"
USD_CODE = "R01235"
START = dt.date(1996, 12, 1)
FIRST_YEAR = 1997


def parse_dynamic_xml(content: bytes) -> list[tuple[dt.date, str]]:
    """Записи ``XML_dynamic.asp``: [(дата, курс за 1 единицу валюты строкой с точкой)].

    Ответ ЦБ в windows-1251; курс — с запятой и номиналом (``<Nominal>``)."""
    root = ET.fromstring(content)
    out = []
    for rec in root.findall("Record"):
        day = dt.datetime.strptime(rec.get("Date"), "%d.%m.%Y").date()
        value = rec.findtext("Value").replace(",", ".").strip()
        nominal = int(rec.findtext("Nominal") or "1")
        if nominal != 1:
            value = format(float(value) / nominal, ".6f")
        out.append((day, value))
    return sorted(out)


def fetch_usd(start: dt.date = START, end: dt.date | None = None, session=None) -> list[tuple[dt.date, str]]:
    end = end or dt.date.today()
    session = session or make_session()
    params = {"date_req1": start.strftime("%d/%m/%Y"), "date_req2": end.strftime("%d/%m/%Y"), "VAL_NM_RQ": USD_CODE}
    resp = get_with_retry(session, CBR_DYNAMIC_URL, params=params)
    resp.raise_for_status()
    records = parse_dynamic_xml(resp.content)
    if not records:
        raise RuntimeError("ЦБ РФ вернул пустой ряд курсов")
    return records


def annual_averages(records: list[tuple[dt.date, str]], through: dt.date, first_year: int = FIRST_YEAR) -> list[dict]:
    """Среднегодовые курсы по календарным дням (и для сравнения — по датам установления).

    ``through`` — последний день, на который ряд считается известным (дата выгрузки):
    год позже неё не считается, текущий год считается по ``through`` и помечается
    ``complete = false``."""
    dates = [d for d, _ in records]
    rates = [float(v) for _, v in records]
    rows = []
    for year in range(first_year, through.year + 1):
        last = min(dt.date(year, 12, 31), through)
        day, total, days = dt.date(year, 1, 1), 0.0, 0
        while day <= last:
            i = bisect_right(dates, day) - 1
            if i < 0:
                raise ValueError(f"нет курса, действующего на {day}")
            total += rates[i]
            days += 1
            day += dt.timedelta(days=1)
        setting = [r for d, r in zip(dates, rates) if d.year == year and d <= last]
        rows.append({
            "year": year,
            "avg_rate": round(total / days, 4),
            "avg_rate_setting_dates": round(sum(setting) / len(setting), 4) if setting else "",
            "days": days,
            "setting_dates": len(setting),
            "complete": "true" if last == dt.date(year, 12, 31) else "false",
        })
    return rows


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def update(end: dt.date | None = None, daily_path: Path = FX_DAILY_CSV, annual_path: Path = FX_ANNUAL_CSV) -> list[dict]:
    """Загрузить ряд курсов и записать оба CSV. Возвращает среднегодовые курсы."""
    end = end or dt.date.today()
    records = fetch_usd(START, end)
    write_csv(daily_path, ["date", "rate"], [{"date": d.isoformat(), "rate": v} for d, v in records])
    annual = annual_averages(records, end)
    write_csv(annual_path, ["year", "avg_rate", "avg_rate_setting_dates", "days", "setting_dates", "complete"], annual)
    log.info("fx: %s daily rates %s – %s, %s years", len(records), records[0][0], records[-1][0], len(annual))
    return annual
