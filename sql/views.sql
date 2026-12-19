-- Витрины для анализа. Создаются командой `build` после загрузки данных.
-- Все суммы — в рублях. Витрины не агрегируют строки: каждая строка витрины —
-- строка печатной формы. Перед суммированием отберите один уровень иерархии
-- (row_kind / is_leaf), см. docs/database.md.

------------------------------------------------------------------------------
-- Отчёты с атрибутами источника
------------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_report AS
SELECT
    r.report_id,
    r.publication_type,
    r.form_code,
    f.name_ru              AS form_name,
    r.report_date,
    r.period_year,
    r.period_months,
    r.report_date_source,
    r.is_latest,
    r.n_sheets,
    r.n_rows,
    r.quality_flags,
    r.published_at,
    s.url                  AS source_url,
    s.local_path           AS source_local_path,
    s.sha256               AS source_sha256
FROM report r
JOIN form f USING (form_code)
JOIN source_file s USING (file_id);

------------------------------------------------------------------------------
-- Строки форм с наименованием (report_row хранит indicator_id, текст — в indicator)
------------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_row AS
SELECT rr.* EXCLUDE (indicator_id), ind.indicator_name, rr.indicator_id
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id;

------------------------------------------------------------------------------
-- Длинная плоская витрина: одно значение показателя на строку
------------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_value AS
SELECT
    r.report_id,
    r.publication_type,
    r.form_code,
    r.report_date,
    r.period_year,
    r.period_months,
    r.is_latest,
    sh.sheet_id,
    sh.sheet_name,
    rr.section,
    sh.sheet_role,
    rr.row_id,
    rr.source_row_number,
    rr.row_order,
    ind.indicator_name,
    rr.line_code,
    rr.admin_code,
    rr.classification_code,
    rr.classification_tail,
    rr.section_code,
    rr.target_code,
    rr.expense_type_code,
    rr.kosgu_code,
    rr.row_kind,
    rr.is_leaf,
    v.measure_code,
    m.unit                 AS measure_unit,
    v.value,
    v.value_raw,
    v.source_column
FROM report_value v
JOIN report_row rr USING (row_id)
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN measure m ON m.measure_code = v.measure_code;

------------------------------------------------------------------------------
-- Широкие витрины по разделам (одна строка формы — одна строка витрины)
------------------------------------------------------------------------------

CREATE OR REPLACE VIEW v_budget_row AS
SELECT
    r.report_id, r.publication_type, r.form_code, r.report_date, r.period_year, r.period_months, r.is_latest,
    sh.sheet_id, sh.sheet_name, rr.section, sh.sheet_role,
    rr.row_id, rr.source_row_number, rr.row_order, ind.indicator_name, rr.line_code,
    rr.admin_code, rr.classification_code, rr.classification_tail,
    rr.section_code, rr.target_code, rr.expense_type_code, rr.kosgu_code,
    rr.row_kind, rr.is_leaf, rr.is_total_marker,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_law')               AS approved_law,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_schedule_initial')  AS approved_schedule_initial,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_schedule')          AS approved_schedule,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_assignments')       AS approved_assignments,
    max(v.value) FILTER (WHERE v.measure_code = 'executed')                   AS executed,
    max(v.value) FILTER (WHERE v.measure_code = 'unexecuted_assignments')     AS unexecuted_assignments,
    max(v.value) FILTER (WHERE v.measure_code = 'execution_pct')              AS execution_pct,
    max(v.value_raw) FILTER (WHERE v.measure_code = 'execution_pct')          AS execution_pct_raw
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE rr.section IN ('income', 'expense', 'deficit', 'financing', 'summary')
GROUP BY ALL;

CREATE OR REPLACE VIEW v_income AS
SELECT * EXCLUDE (section_code, target_code, expense_type_code)
FROM v_budget_row WHERE section = 'income';

CREATE OR REPLACE VIEW v_expense AS
SELECT * EXCLUDE (classification_tail)
FROM v_budget_row WHERE section = 'expense';

CREATE OR REPLACE VIEW v_financing AS
SELECT * EXCLUDE (section_code, target_code, expense_type_code)
FROM v_budget_row WHERE section = 'financing';

-- Форма 0507012: использование резервных фондов
CREATE OR REPLACE VIEW v_reserve_fund AS
SELECT
    r.report_id, r.report_date, r.period_year, r.is_latest, sh.sheet_role,
    rr.row_id, rr.source_row_number, ind.indicator_name AS spending_unit_name, rr.admin_code,
    json_extract_string(rr.attributes, '$."наименование нормативного (правового) акта, дата и номер"') AS legal_act,
    rr.attributes, rr.row_kind,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_act')      AS approved_act,
    max(v.value) FILTER (WHERE v.measure_code = 'approved_schedule') AS approved_schedule,
    max(v.value) FILTER (WHERE v.measure_code = 'executed')          AS executed
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE sh.section = 'reserve_fund'
GROUP BY ALL;

-- Форма 0507019: баланс
CREATE OR REPLACE VIEW v_balance AS
SELECT
    r.report_id, r.report_date, r.period_year, r.is_latest, sh.sheet_role,
    rr.row_id, rr.source_row_number, ind.indicator_name, rr.line_code,
    rr.classification_code AS off_balance_account, rr.row_kind,
    max(v.value) FILTER (WHERE v.measure_code = 'opening_budget_activity') AS opening_budget_activity,
    max(v.value) FILTER (WHERE v.measure_code = 'opening_temp_custody')    AS opening_temp_custody,
    max(v.value) FILTER (WHERE v.measure_code = 'opening_extrabudget')     AS opening_extrabudget,
    max(v.value) FILTER (WHERE v.measure_code = 'opening_total')           AS opening_total,
    max(v.value) FILTER (WHERE v.measure_code = 'closing_budget_activity') AS closing_budget_activity,
    max(v.value) FILTER (WHERE v.measure_code = 'closing_temp_custody')    AS closing_temp_custody,
    max(v.value) FILTER (WHERE v.measure_code = 'closing_extrabudget')     AS closing_extrabudget,
    max(v.value) FILTER (WHERE v.measure_code = 'closing_total')           AS closing_total
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE sh.section = 'balance'
GROUP BY ALL;

-- Форма 0507020: финансовые результаты
CREATE OR REPLACE VIEW v_financial_results AS
SELECT
    r.report_id, r.report_date, r.period_year, r.is_latest,
    rr.row_id, rr.source_row_number, ind.indicator_name, rr.line_code, rr.kosgu_code, rr.row_kind,
    max(v.value) FILTER (WHERE v.measure_code = 'budget_activity') AS budget_activity,
    max(v.value) FILTER (WHERE v.measure_code = 'temp_custody')    AS temp_custody,
    max(v.value) FILTER (WHERE v.measure_code = 'extrabudget')     AS extrabudget,
    max(v.value) FILTER (WHERE v.measure_code = 'total')           AS total
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE sh.section = 'financial_results'
GROUP BY ALL;

-- Форма 0507024: исполнение судебных решений
CREATE OR REPLACE VIEW v_court_decisions AS
SELECT
    r.report_id, r.publication_type, r.report_date, r.period_year, r.period_months, r.is_latest, sh.sheet_role,
    rr.row_id, rr.source_row_number, ind.indicator_name AS spending_unit_name, rr.admin_code, rr.kosgu_code, rr.row_kind,
    max(v.value) FILTER (WHERE v.measure_code = 'court_opening_unexecuted') AS opening_unexecuted,
    max(v.value) FILTER (WHERE v.measure_code = 'court_accepted')           AS accepted,
    max(v.value) FILTER (WHERE v.measure_code = 'court_decreased')          AS decreased,
    max(v.value) FILTER (WHERE v.measure_code = 'court_executed')           AS executed,
    max(v.value) FILTER (WHERE v.measure_code = 'court_revaluation')        AS revaluation,
    max(v.value) FILTER (WHERE v.measure_code = 'court_closing_unexecuted') AS closing_unexecuted,
    max(v.value) FILTER (WHERE v.measure_code = 'doc_count')                AS doc_count,
    max(v.value) FILTER (WHERE v.measure_code = 'doc_amount')               AS doc_amount
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE sh.section = 'court_decisions'
GROUP BY ALL;

-- Форма 0507060: движение денежных средств
CREATE OR REPLACE VIEW v_cash_flow AS
SELECT
    r.report_id, r.form_code, r.report_date, r.period_year, r.is_latest, sh.sheet_role,
    rr.row_id, rr.source_row_number, ind.indicator_name, rr.line_code, rr.kosgu_code,
    rr.classification_code AS budget_code, rr.row_kind,
    max(v.value) FILTER (WHERE v.measure_code = 'reporting_period') AS reporting_period,
    max(v.value) FILTER (WHERE v.measure_code = 'previous_period')  AS previous_period,
    max(v.value) FILTER (WHERE v.measure_code = 'amount')           AS amount
FROM report_row rr
LEFT JOIN indicator ind ON ind.indicator_id = rr.indicator_id
JOIN report_sheet sh ON sh.sheet_id = rr.sheet_id
JOIN report r ON r.report_id = rr.report_id
LEFT JOIN report_value v ON v.row_id = rr.row_id
WHERE sh.section = 'cash_flow'
GROUP BY ALL;

------------------------------------------------------------------------------
-- Основные итоги каждого отчёта: доходы, расходы, дефицит, источники (исполнено)
------------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_main_totals AS
WITH t AS (
    SELECT
        b.*,
        lower(coalesce(b.indicator_name, '')) AS lname,
        CASE WHEN b.line_code IN ('010', '200', '450', '500') THEN 0 WHEN b.row_kind = 'total' THEN 1 ELSE 2 END AS prio,
        -- расходы и результат исполнения: полный итог расходов — на листах итогов/ФКР/КОСГУ;
        -- ведомственная структура публикуется открытой частью (итог меньше)
        CASE b.sheet_role WHEN 'expense_total' THEN 0 WHEN 'expense_by_function' THEN 1
                          WHEN 'expense_by_kosgu' THEN 2 WHEN 'summary' THEN 3 ELSE 4 END AS sheet_prio,
        -- доходы и источники: сначала лист своего раздела, затем сводный. Сводный лист «КОСГУ»
        -- 0503117 2010–2015 гг. печатает итоги по-своему (на 01.08.2011 — рядом с графой
        -- «за июль»), поэтому он не должен перебивать лист доходов
        CASE WHEN starts_with(coalesce(b.sheet_role, ''), b.section) THEN 0
             WHEN b.sheet_role = 'summary' THEN 1 ELSE 2 END AS own_sheet_prio,
        -- строки без кодов (исторические сводки 2005 г.): «Всего доходов…», «ИТОГО» —
        -- итог; «ПРОДАЖА ВАЛЮТЫ» и т. п. — нет
        CASE WHEN regexp_matches(lower(coalesce(b.indicator_name, '')), '(^|[\s\-–—])(всего|итого)') THEN 0 ELSE 1 END AS name_prio
    FROM v_budget_row b
    WHERE b.executed IS NOT NULL
      AND b.section IN ('income', 'expense', 'deficit', 'financing')
      AND (b.row_kind = 'total' OR b.section = 'deficit')
      -- внутренние и внешние источники на разных листах без общего итога (оперативные
      -- отчёты, ежемесячные 2005 г.): итог одного из листов — не итог источников
      AND NOT (b.section = 'financing' AND (b.sheet_role IN ('financing_internal', 'financing_external')
                                            OR regexp_matches(lower(coalesce(b.indicator_name, '')), 'внутренн|внешн')))
),
items AS (
    SELECT *,
        CASE
            WHEN section <> 'deficit' THEN section
            WHEN line_code = '450' OR regexp_matches(lname, 'результат') OR (regexp_matches(lname, 'дефицит') AND regexp_matches(lname, 'профицит')) THEN 'balance'
            WHEN regexp_matches(lname, 'профицит|превышение доходов') THEN 'surplus_only'
            WHEN regexp_matches(lname, 'дефицит|превышение расходов') THEN 'deficit_only'
        END AS item
    FROM t
),
ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY report_id, item
        ORDER BY CASE WHEN item IN ('income', 'financing') THEN own_sheet_prio * 10 + prio ELSE prio * 10 + sheet_prio END,
                 name_prio, sheet_id, row_order) AS rn
    FROM items WHERE item IS NOT NULL
),
p AS (
    SELECT
        r.report_id, r.publication_type, r.form_code, r.report_date, r.period_year, r.period_months, r.is_latest,
        max(executed) FILTER (WHERE item = 'income')       AS income_executed,
        max(executed) FILTER (WHERE item = 'expense')      AS expense_executed,
        max(sheet_role) FILTER (WHERE item = 'expense')    AS expense_sheet_role,
        max(executed) FILTER (WHERE item = 'balance')      AS balance_printed,
        max(executed) FILTER (WHERE item = 'surplus_only') AS surplus_printed,
        max(executed) FILTER (WHERE item = 'deficit_only') AS deficit_printed,
        max(executed) FILTER (WHERE item = 'financing')    AS financing_executed
    FROM report r
    LEFT JOIN ranked t ON t.report_id = r.report_id AND t.rn = 1
    GROUP BY ALL
)
SELECT
    report_id, publication_type, form_code, report_date, period_year, period_months, is_latest,
    income_executed,
    -- итог расходов, как напечатан; expense_sheet_role показывает лист-источник:
    -- expense_by_admin / expense_by_program — открытая часть ведомственной структуры
    expense_executed,
    expense_sheet_role,
    -- результат исполнения (профицит «+», дефицит «−»), как напечатан в форме;
    -- если дефицит и профицит даны разными строками — собирается из них
    balance_executed,
    income_executed - expense_executed AS income_minus_expense,
    -- полные расходы: если напечатан только итог открытой части, расходы = доходы − результат
    -- исполнения (результат = −источники, если строки результата нет). Открытая часть —
    -- ведомственная структура (месячные 0503117 2016–2021 гг.) и все листы расходов 0507011
    -- (начиная с отчёта за 2008 г. итог 0507011 меньше общего итога расходов на 0,8–11 трлн руб.)
    CASE WHEN (expense_sheet_role IN ('expense_by_admin', 'expense_by_program') OR form_code = '0507011')
              AND coalesce(balance_executed, -financing_executed) IS NOT NULL
         THEN income_executed - coalesce(balance_executed, -financing_executed)
         ELSE expense_executed END AS expense_full_estimate,
    financing_executed
FROM (
    SELECT *,
        coalesce(balance_printed,
                 CASE WHEN surplus_printed IS NOT NULL OR deficit_printed IS NOT NULL
                      THEN coalesce(surplus_printed, 0) - abs(coalesce(deficit_printed, 0)) END) AS balance_executed
    FROM p
);
