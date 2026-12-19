"""Отчёт о качестве и полноте данных: docs/qa-report.md.

Все цифры отчёта вычисляются из базы, поэтому после обновления данных достаточно
выполнить ``python -m roskazna_fb qa``.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import duckdb

from .config import DB_PATH, ROOT

log = logging.getLogger(__name__)

QA_REPORT = ROOT / "docs" / "qa-report.md"


def _md_table(con, sql: str, floatfmt: str = "{:,.1f}") -> str:
    rel = con.execute(sql)
    cols = [d[0] for d in rel.description]
    rows = rel.fetchall()
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        cells = []
        for v in r:
            if v is None:
                cells.append("")
            elif isinstance(v, float):
                cells.append(floatfmt.format(v).replace(",", " "))
            elif isinstance(v, int) and not isinstance(v, bool):
                cells.append(f"{v:,}".replace(",", " "))
            else:
                cells.append(str(v).replace("|", "\\|"))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def build_report(db_path: Path = DB_PATH, out: Path = QA_REPORT) -> None:
    con = duckdb.connect(str(db_path), read_only=True)
    leaf_sql = (ROOT / "sql" / "qa_leaf_sums.sql").read_text(encoding="utf-8")
    con.execute("CREATE TEMP TABLE qa_leaf AS " + "\n".join(
        line for line in leaf_sql.splitlines() if not line.startswith("--")).rstrip().rstrip(";"))
    parts: list[str] = []
    add = parts.append
    add("# Отчёт о качестве данных\n")
    add(f"Сформирован {dt.date.today().isoformat()} командой `python -m roskazna_fb qa` по базе `{db_path.relative_to(ROOT).as_posix()}`.\n")

    add("## Объём\n")
    add(_md_table(con, """
        SELECT 'архивов (source_file)' AS объект, count(*) AS количество FROM source_file
        UNION ALL SELECT 'карточек каталога', count(*) FROM catalog_card
        UNION ALL SELECT 'файлов в архивах (workbook)', count(*) FROM workbook
        UNION ALL SELECT 'отчётов (report)', count(*) FROM report
        UNION ALL SELECT 'листов (report_sheet)', count(*) FROM report_sheet
        UNION ALL SELECT 'наименований показателей (indicator)', count(*) FROM indicator
        UNION ALL SELECT 'строк форм (report_row)', count(*) FROM report_row
        UNION ALL SELECT 'значений (report_value)', count(*) FROM report_value
        UNION ALL SELECT 'значений без распознанного показателя', count(*) FROM report_value WHERE measure_code IS NULL
    """))

    from .build import INTEGRITY_SQL

    add("\n## Целостность ключей\n")
    add("У таблиц фактов `report_row` и `report_value` ограничения PRIMARY KEY / FOREIGN KEY "
        "не объявлены (индексы DuckDB занимали ≈ 0,9 ГБ). Логические ключи проверяются здесь; "
        "во всех строках должен быть 0.\n")
    add(_md_table(con, INTEGRITY_SQL))

    add("\n## Разбор файлов\n")
    add(_md_table(con, """
        SELECT detected_format AS формат, parse_status AS статус, count(*) AS файлов,
               string_agg(DISTINCT parse_message, '; ') FILTER (WHERE parse_status <> 'parsed') AS примечание
        FROM workbook GROUP BY ALL ORDER BY 1, 2
    """))
    add("\n" + _md_table(con, """
        SELECT parser AS парсер, count(*) AS листов, sum(rows_parsed) AS строк
        FROM report_sheet GROUP BY ALL ORDER BY 2 DESC
    """))

    add("\n## Покрытие по типам публикаций и формам\n")
    add(_md_table(con, """
        SELECT publication_type AS тип, form_code AS форма, count(*) AS отчётов,
               min(report_date) AS первая_дата, max(report_date) AS последняя_дата, sum(n_rows) AS строк
        FROM report GROUP BY ALL ORDER BY 1, 2
    """))

    add("\n## Отчёты по годам (число отчётных дат с данными)\n")
    add(_md_table(con, """
        SELECT year(report_date) AS год,
               count(DISTINCT report_date) FILTER (WHERE publication_type = 'monthly')     AS ежемесячные,
               count(DISTINCT report_date) FILTER (WHERE publication_type = 'quarterly')   AS квартальные,
               count(DISTINCT report_date) FILTER (WHERE publication_type = 'annual')      AS годовые,
               count(DISTINCT report_date) FILTER (WHERE publication_type = 'operational') AS оперативные
        FROM report GROUP BY 1 ORDER BY 1
    """))

    add("\n## Признаки качества отчётов\n")
    add(_md_table(con, """
        SELECT coalesce(quality_flags, '—') AS признаки, count(*) AS отчётов
        FROM report GROUP BY 1 ORDER BY 2 DESC
    """))
    add("\n" + _md_table(con, """
        SELECT r.publication_type AS тип, r.form_code AS форма, r.report_date AS дата, r.quality_flags AS признаки,
               regexp_extract(s.file_path, '[^/]+$') AS архив
        FROM report r JOIN source_file s USING (file_id)
        WHERE r.quality_flags IS NOT NULL ORDER BY 3, 1, 2
    """))

    add("\n## Единицы измерения листов\n")
    add(_md_table(con, """
        SELECT coalesce(unit_raw, '—') AS единица, unit_multiplier AS множитель, unit_source AS источник, count(*) AS листов
        FROM report_sheet GROUP BY ALL ORDER BY 4 DESC
    """))

    add("\n## Сверка основных итогов: январские отчёты (итоги года), млрд руб.\n")
    add("Доходы, расходы, результат исполнения и источники — строки-итоги каждого отчёта "
        "(`v_main_totals`). Расходы — полные (`expense_full_estimate`); `расходы_0507011_напечатано` — "
        "итог 0507011 как напечатан (начиная с отчёта за 2008 г. — открытая часть). Пустое сальдо — в книге нет "
        "строки результата исполнения.\n")
    add(_md_table(con, """
        WITH a AS (SELECT * FROM v_main_totals WHERE is_latest AND month(report_date) = 1 AND income_executed IS NOT NULL)
        SELECT m.report_date AS дата, m.form_code AS форма_месячного,
               round(m.income_executed / 1e9, 1) AS доходы_мес,
               round(y.income_executed / 1e9, 1) AS доходы_0507011,
               round(m.expense_full_estimate / 1e9, 1) AS расходы_мес_полные,
               round(y.expense_full_estimate / 1e9, 1) AS расходы_0507011_полные,
               round(y.expense_executed / 1e9, 1) AS расходы_0507011_напечатано,
               round(m.balance_executed / 1e9, 1) AS сальдо_мес,
               round(m.financing_executed / 1e9, 1) AS источники_мес
        FROM a m
        LEFT JOIN a y ON y.report_date = m.report_date AND y.publication_type = 'annual' AND y.form_code = '0507011'
        WHERE m.publication_type = 'monthly'
        ORDER BY 1
    """))

    add("\n## Контроль иерархии: сумма листовых строк против итога листа\n")
    add("Доля листов, где сумма «исполнено» по строкам `is_leaf` отличается от итоговой строки "
        "листа меньше чем на 0,1 %. Расхождения — следствие эвристики `is_leaf` и особенностей "
        "печатных форм (см. docs/database.md, раздел «Иерархия»).\n")
    add(_md_table(con, """
        SELECT form_code AS форма, sheet_role AS роль_листа, count(*) AS листов,
               count(*) FILTER (WHERE rel_diff < 0.001) AS сходится,
               round(100.0 * count(*) FILTER (WHERE rel_diff < 0.001) / count(*), 1) AS доля_проц,
               round(100 * median(rel_diff), 3) AS медиана_расхождения_проц
        FROM qa_leaf GROUP BY ALL ORDER BY 1, 2
    """, floatfmt="{:.1f}"))

    add("\n## Расходы 0507011: суммирование по группам видов расходов\n")
    add("В листах 2.1–2.3 плановые показатели заданы на уровне группы ВР (100, 200, …), исполнение — "
        "и на уровне группы, и на уровне вида. С 2019 г. группы ВР агрегирующих строк нацпроектов "
        "(`expense_type_group_np`) повторяют исполнение направлений. Итог листа должны давать: "
        "роспись — сумма строк `row_kind LIKE 'expense_type_group%'`, исполнение — сумма строк "
        "`row_kind = 'expense_type_group'`. Отчёты до 01.01.2012 (старые КВР без групп) не входят.\n")
    add(_md_table(con, """
        WITH t AS (
            SELECT sheet_id, form_code, sheet_role,
                   arg_min(executed, row_order) FILTER (WHERE row_kind = 'total') AS total_exec,
                   arg_min(approved_schedule, row_order) FILTER (WHERE row_kind = 'total') AS total_sched,
                   sum(executed) FILTER (WHERE row_kind = 'expense_type_group') AS grp_exec,
                   sum(approved_schedule) FILTER (WHERE row_kind LIKE 'expense_type_group%') AS grp_sched
            FROM v_budget_row WHERE form_code = '0507011' AND section = 'expense'
            GROUP BY ALL
        )
        SELECT sheet_role AS роль_листа, count(*) AS листов,
               count(*) FILTER (WHERE abs(grp_exec - total_exec) <= 0.001 * abs(total_exec)) AS сходится_исполнение,
               count(*) FILTER (WHERE abs(grp_sched - total_sched) <= 0.001 * abs(total_sched)) AS сходится_роспись
        FROM t WHERE total_exec IS NOT NULL AND grp_exec IS NOT NULL GROUP BY 1 ORDER BY 1
    """))

    add("\n## Нераспознанные колонки (measure_code IS NULL)\n")
    add("Значения сохранены; смысл колонки — в `report_column.header_text`. Самые частые шапки:\n")
    add(_md_table(con, """
        SELECT r.form_code AS форма, left(c.header_text, 90) AS шапка, count(DISTINCT c.sheet_id) AS листов
        FROM report_column c JOIN report_sheet s USING (sheet_id) JOIN report r USING (report_id)
        WHERE c.role = 'measure' AND c.measure_code IS NULL
        GROUP BY ALL ORDER BY 3 DESC LIMIT 30
    """))
    con.close()
    out.write_text("\n".join(parts) + "\n", encoding="utf-8")
    log.info("QA report written to %s", out.relative_to(ROOT))
