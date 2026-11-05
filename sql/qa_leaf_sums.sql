-- Контроль иерархии: сумма «исполнено» по листовым строкам (is_leaf) против итоговой строки листа.
-- Для каждого листа доходов/расходов/источников с итоговой строкой.
WITH rows AS (
    SELECT b.report_id, b.publication_type, b.form_code, b.report_date, b.sheet_id, b.sheet_name, b.sheet_role,
           b.section, b.row_kind, b.is_leaf, b.row_order, b.executed
    FROM v_budget_row b
    WHERE b.section IN ('income', 'expense', 'financing') AND b.executed IS NOT NULL
),
tot AS (
    SELECT sheet_id, section, arg_min(executed, row_order) AS total_executed
    FROM rows WHERE row_kind = 'total' GROUP BY ALL
),
leaf AS (
    SELECT report_id, publication_type, form_code, report_date, sheet_id, sheet_name, sheet_role, section,
           sum(executed) FILTER (WHERE is_leaf AND row_kind <> 'total') AS leaf_sum,
           count(*) FILTER (WHERE is_leaf AND row_kind <> 'total') AS n_leaf
    FROM rows GROUP BY ALL
)
SELECT l.*, t.total_executed,
       CASE WHEN t.total_executed <> 0 THEN abs(l.leaf_sum - t.total_executed) / abs(t.total_executed) END AS rel_diff
FROM leaf l JOIN tot t USING (sheet_id, section);
