# База данных

База собирается командой `python -m roskazna_fb build` в файл DuckDB
`data/db/roskazna_fb.duckdb` (≈0,4 ГБ, в git не хранится) и выгружается командой
`python -m roskazna_fb export` в Parquet `data/export/<таблица>.parquet` (хранится в git LFS).
DDL — [`sql/schema.sql`](../sql/schema.sql), витрины — [`sql/views.sql`](../sql/views.sql).

## Принципы

1. **Происхождение каждой цифры.** Любое значение прослеживается до архива на портале
   (`source_file.url`, `sha256`), файла внутри архива (`workbook`), листа (`report_sheet`),
   номера строки Excel (`report_row.source_row_number`) и буквы колонки
   (`report_value.source_column`).
2. **Строка формы — единица хранения.** Формы печатают итоги, разделы, группы и детализацию
   вперемешку. База сохраняет все строки, а уровень строки описывает полями
   `row_kind` и `is_leaf`. Агрегирование — задача запроса (см. «Иерархия»).
3. **Длинный формат значений.** Набор граф различается между формами и годами, поэтому
   значения хранятся в `report_value` (строка × колонка), а смысл колонки — в справочнике
   показателей `measure` и в таблице `report_column` (текст шапки).
4. **Коды — строки.** Ведущие нули, буквы в ЦСР («012015111F», «152Э273220») и КОСГУ («12K»)
   сохраняются. Маркеры итога x/х в кодовых колонках записываются в `is_total_marker`.
5. **Рубли.** Денежные значения приведены к рублям умножением на `report_sheet.unit_multiplier`
   (листы в тыс. руб. 2004–2007 гг., PDF 1997–2004 гг.). Исходный текст ячейки, если ячейка была
   строкой, — в `value_raw`.
6. **Компактность.** Наименования строк вынесены в справочник `indicator` (46 тыс. различных
   текстов на 6,3 млн строк). У таблиц фактов `report_row` и `report_value` ограничения
   PRIMARY KEY / FOREIGN KEY не объявлены: индексы DuckDB для них занимали ≈ 0,9 ГБ из 1,5 ГБ.
   Ключи этих таблиц логические; уникальность и ссылки проверяются после каждой сборки
   (лог `build` и раздел «Целостность ключей» в [qa-report.md](qa-report.md)).

## Схема

```mermaid
erDiagram
    publication_type ||--o{ source_file : ""
    source_file ||--o{ catalog_card : "карточки каталога"
    source_file ||--o{ workbook : "файлы в архиве"
    source_file ||--o{ report : ""
    form ||--o{ report : ""
    report ||--o{ report_sheet : "листы"
    workbook ||--o{ report_sheet : ""
    sheet_role ||--o{ report_sheet : ""
    report_sheet ||--o{ report_column : "колонки"
    report_sheet ||--o{ report_row : "строки"
    report ||--o{ report_row : ""
    indicator ||--o{ report_row : "наименование"
    report_row ||--o{ report_value : "значения"
    measure ||--o{ report_value : ""
    measure ||--o{ report_column : ""
```

### Справочники

| Таблица | Ключ | Содержание |
|---|---|---|
| `publication_type` | `publication_type` | annual, quarterly, monthly, operational; `filter_id` — значение фильтра на портале |
| `form` | `form_code` | коды ОКУД (0503117, 0507011, …) и псевдокоды `operational`, `legacy`, `legacy_pdf`; неизвестные коды из имён файлов добавляются при сборке с пометкой «не описана» |
| `sheet_role` | `sheet_role` | роль листа (`income_by_admin`, `expense_by_function`, …) и раздел (`section`) |
| `measure` | `measure_code` | показатель (графа) и единица: RUB, PCT, COUNT |

### Происхождение

| Таблица | Ключ | Одна запись — | Важные поля |
|---|---|---|---|
| `source_file` | `file_id` (= `sha1(file_path)[:12]`) | ZIP-архив на портале | `url`, `local_path`, `size_bytes`, `sha256`, `downloaded_at` |
| `catalog_card` | `card_id` | карточка каталога (тип × год фильтра × позиция) | `card_title`, `card_report_date`, `published_at_raw` |
| `workbook` | `member_id` (`<file_id>:<n>`) | файл в архиве | `member_name` (CP866 → Unicode), `detected_format`, `sha256`, `parse_status` |
| `report` | `report_id` | форма одного архива на одну отчётную дату | `form_code`, `report_date`, `period_year`, `period_months`, `is_latest`, `quality_flags` |
| `report_sheet` | `sheet_id` | таблица листа книги в отчёте (обычно лист = таблица) | `section`, `sheet_role`, `unit_raw`, `unit_multiplier`, `unit_source`, строки шапки, `parser` |
| `report_column` | (`sheet_id`, `source_column`) | колонка листа | `header_text`, `role`, `measure_code` |

`report.report_date` — дата среза «на 1 число». `period_year` и `period_months` — к какому
году и сколько месяцев с начала года относятся данные: отчёт на 1 января содержит итоги
предыдущего года (`period_months = 12`). `report_date_source` показывает, откуда взята дата
(`header` — шапка книги; затем имя книги, имя архива, заголовок карточки). Если дату шапки
не подтверждает ни один другой источник, а имя книги, имя архива и карточка согласны между
собой, берётся их дата (опечатка в шапке; признак `date_mismatch_header`).

Если на листе ниже первой таблицы начинается таблица с другой шапкой (0507060 2009–2020 гг.:
раздел 3.1 «Аналитическая информация» с графами «Код по БК | Сумма»), каждая таблица — отдельная
запись `report_sheet` с тем же `member_id`, `sheet_index` и `sheet_name`; таблицы различаются
`header_first_row` / `data_first_row`, у каждой свои `report_column`.

`report.is_latest` — признак последнего опубликованного отчёта для (тип публикации, форма,
дата). Дубли возникают, когда портал публикует несколько архивов на одну дату (например,
месячный отчёт на 01.04.2026 и ссылки карточек 2009 г. на отчёты 2011 г.).

### Факты

**`indicator`** — справочник наименований строк: `indicator_id`, `indicator_name` (текст без
переносов и лишних пробелов). Одно и то же наименование в разных отчётах и листах имеет один
`indicator_id`.

**`report_row`** — строка печатной формы. Для запросов с наименованием удобна витрина `v_row`
(`report_row` + `indicator_name`).

| Поле | Содержание |
|---|---|
| `row_id`, `report_id`, `sheet_id` | логический ключ строки и ссылки на отчёт и лист |
| `section` | раздел строки: `income`, `expense`, `deficit`, `financing`, `balance`, `financial_results`, `court_decisions`, `cash_flow`, `reserve_fund`, `extrabudget`, `summary`, `other`. Обычно совпадает с разделом листа; в сводных листах (2004–2007 гг., PDF) раздел переключается строками-заголовками |
| `source_row_number`, `row_order` | номер строки Excel (для PDF — порядковый номер) и порядок на листе |
| `indicator_id` | наименование показателя → `indicator`; NULL — строка без наименования |
| `line_code` | код строки формы (010 — доходы, 200 — расходы, 450 — результат исполнения, 500 — источники, 520 / 620 / 700 …) |
| `admin_code` | глава по БК: главный администратор доходов/источников, главный распорядитель (3 знака); на листах «без администратора» в 0503117 — `000` |
| `classification_tail` | код дохода/источника без главы (17 знаков) |
| `classification_code` | полный код: КБК дохода/источника (глава + 17 = 20 знаков), расходов (глава + Рз/Пр + ЦСР + ВР = 20; без главы — 17), код по БК в 0507060, номер забалансового счёта в 0507019 |
| `section_code` | раздел/подраздел (Рз/Пр, в 2005–2010 — ФКР), 4 знака |
| `target_code` | целевая статья (ЦСР): 7 знаков до 2014 г., 10 знаков с 2014 г. |
| `expense_type_code` | вид расходов (ВР), 3 знака |
| `kosgu_code` | КОСГУ / ЭКР (3 знака), в т. ч. с буквами |
| `code_raw` | исходные значения кодовых колонок через « \| » |
| `is_total_marker` | в кодовой колонке стоит x/х — итоговая строка |
| `row_kind` | уровень строки (см. ниже) |
| `is_leaf` | строка — лист иерархии (эвристика, см. ниже) |
| `attributes` | JSON с текстовыми колонками: НПА и № п/п в 0507012, даты и основания операций в 0507062/0507063, раздел и страница в PDF |

**`report_value`** — значение одной колонки строки.

| Поле | Содержание |
|---|---|
| `row_id`, `source_column` | ключ: строка и буква колонки Excel |
| `measure_code` | показатель; `NULL` — колонка числовая, но её шапка не сопоставлена с показателем (смысл — в `report_column.header_text`) |
| `value` | `DECIMAL(38,6)`: рубли (× `unit_multiplier`) для денежных и нераспознанных колонок; проценты и штуки — как в источнике |
| `value_raw` | исходный текст ячейки, если ячейка была строкой («37 283 772 222 778,74», «в 1,7 раза») |

Пустая ячейка не равна нулю: значения для пустых ячеек не создаются.

### Показатели (measure)

| Код | Показатель | Где |
|---|---|---|
| `approved_assignments` | утверждённые бюджетные назначения | 0503117 |
| `approved_law` | утверждено федеральным законом о бюджете | 0507011, исторические макеты, 0507017 |
| `approved_schedule` | сводная бюджетная роспись с учётом изменений | 0507011, 0507012 |
| `approved_schedule_initial` | сводная бюджетная роспись без учёта изменений | 0507011 2009–2010 гг. |
| `approved_act` | ассигнования по распорядительному акту | 0507012 |
| `executed` | исполнено (кассовое исполнение нарастающим итогом с начала года) | все формы исполнения |
| `unexecuted_assignments` | неисполненные назначения | 0503117 |
| `execution_pct` | процент исполнения (как в источнике) | 0507011, исторические макеты |
| `deviation` | отклонение (+, −) | исторические макеты 2004–2007 гг. |
| `opening_*`, `closing_*` | остатки на начало года / конец периода: `budget_activity`, `temp_custody`, `extrabudget`, `total` | 0507019 |
| `budget_activity`, `temp_custody`, `extrabudget`, `total` | финансовый результат по видам деятельности | 0507020 |
| `court_*`, `doc_count`, `doc_amount` | движение обязательств по судебным решениям, неисполненные документы | 0507024 |
| `reporting_period`, `previous_period`, `amount` | движение денежных средств | 0507060, 0503060 |

Полный список — таблица `measure`.

## Иерархия строк

### `row_kind`

| Значение | Где | Смысл |
|---|---|---|
| `total` | все | итог: маркер x/х в коде, «…всего», «Итого», строка без кодов с суммами |
| `heading` | все | заголовок без значений («I. Нефинансовые активы») |
| `unnamed` | все | числа без наименования и кодов (контрольная сумма под таблицей в оперативном отчёте на 01.08.2014 и т. п.); не итог и не лист |
| `admin` | доходы, расходы, источники | строка главы (администратора/распорядителя) без других кодов |
| `kbk_group`, `kbk_subgroup`, `kbk_article`, `kbk_subarticle`, `kbk_subtype` | доходы, источники | самый детальный ненулевой сегмент 17-значного кода (элемент — уровень бюджета — не учитывается) |
| `section`, `subsection` | расходы | раздел (XX00) / подраздел |
| `target` | расходы | целевая статья (программа, подпрограмма, мероприятие, направление) |
| `expense_type_group` | расходы | группа ВР (100, 200, …, оканчивается на «00») |
| `expense_type_group_np` | расходы | группа ВР агрегирующей ЦСР нацпроекта («082R3R0000»), под которой есть те же группы ВР направлений (с 2019 г.): план — здесь, исполнение повторяет направления |
| `expense_type` | расходы | вид расходов (121, 244, …) |
| `kosgu` | расходы по КОСГУ | строка КОСГУ |
| `line` | прочие формы, PDF | строка формы без иерархии по кодам |
| `group` | PDF, списочные листы | группа («1. Налоговые доходы»), за которой следует детализация |

Сегменты 17-значного кода без главы:

* доходы: группа (1) + подгруппа (2) + статья (2) + подстатья (3) + элемент (2) + подвид (4) + аналитика (3);
* источники: группа (2) + подгруппа (2) + статья (2) + подстатья (2) + элемент (2) + подвид (4) + аналитика (3).

### `is_leaf`

Строка — лист, если на листе нет её потомков. Правила (модуль `hierarchy.py`):

* **доходы и источники** — потомок совпадает с родителем во всех ненулевых позициях первых
  14 знаков, а аналитика потомка начинается со значащей части аналитики родителя
  (000 → 700 → 710). Строка с ненулевым подвидом — всегда лист. Потомок ищется во всём
  поддереве кода, так как строки с разной аналитикой (410/440) печатаются вперемешку;
* **расходы** — покомпонентно: глава совпадает; раздел XX00 — родитель подразделов XXYY;
  ЦСР, ВР и КОСГУ родителя — префикс без хвостовых нулей (1540990000 → 1540990038,
  100 → 121). Нули внутри кода значимы (4732092002 не родитель 4732092062);
* **строки без кодов** (PDF, списочные листы) — по наименованию («всего», «1. …»).

Эвристика проверяется сравнением суммы листовых строк с итогом листа —
см. [qa-report.md](qa-report.md). Известные причины расхождений:

* в доходах 0503117/0507011 печатаемые итоги статей иногда не равны сумме подстатей
  (например, подвиды 6050 входят в итог элемента, но не статьи) — расхождение ≈ 0,1–0,5 %;
* в оперативных отчётах лист «Источники внутренние» содержит «изменение остатков» и
  встречные потоки, которые не складываются в итог листа;
* в расходах по КОСГУ (оперативные, 0503117 2012–2015 гг.) часть строк КОСГУ — справочные.

### Как агрегировать

| Задача | Правило |
|---|---|
| Итоги доходов/расходов/дефицита/источников на дату | витрина `v_main_totals` |
| Доходы по видам (КБК) | `v_income`, лист `income_no_admin`, строки `is_leaf`; уровень подгруппы — `row_kind = 'kbk_subgroup'` |
| Доходы по администраторам | `v_income`, лист `income_by_admin`, строки `row_kind = 'admin'` |
| Расходы 0507011 по ведомствам (план и исполнение) | `v_expense`, `sheet_role = 'expense_by_admin'`, `row_kind = 'admin'` — сумма строк глав равна итогу листа по обоим показателям |
| Расходы 0507011 по группам ВР | план (закон, роспись) задан на уровне группы ВР, исполнение — и там, и на уровне вида. План — сумма строк `row_kind LIKE 'expense_type_group%'`, исполнение — `row_kind = 'expense_type_group'` (группы ВР агрегирующих строк нацпроектов `expense_type_group_np` повторяют исполнение направлений). Отчёты до 01.01.2012 — старые КВР без групп |
| Расходы по разделам и подразделам | `v_expense`, `sheet_role = 'expense_by_function'`, `row_kind = 'section'` (или `'subsection'`), `section_code <> '0000'` и **один лист на отчёт** — с наибольшей суммой разделов (пример ниже). В 0507011 за 2011–2021 гг. разделы есть на двух листах: 2.2 — открытая часть, 2.4 («ФКР») — все расходы; сумма по обоим листам удваивает расходы |
| Расходы 0503117 (месячные) | по разделам — один лист «ФКР» / «Расходы ФКР» со всеми расходами (отчёты на 01.01.2008–01.03.2022); ведомственная структура (отчёты на 01.02.2009–01.03.2022) — открытая часть; с 01.04.2022 месячный отчёт даёт только итог расходов |

Расходы в 0507011 начиная с отчёта за 2008 г. публикуются только в открытой части: годовой итог
листов расходов меньше общего итога расходов на 0,8–1,5 трлн руб. за 2008–2012 гг., на 1,8–3,8 трлн
за 2013–2021 гг. и на 6–11 трлн за 2022–2025 гг. Полные расходы — `v_main_totals.expense_full_estimate`.

Разделы расходов, какой лист что содержит:

| Отчёты | Листы с ролью `expense_by_function` | Что даёт правило «один лист с наибольшей суммой» |
|---|---|---|
| 0507011 годовые на 01.01.2006–01.01.2008 (за 2005–2007 гг.) | «расходы 2.1» — все расходы; «расходы 2.3 (о)» — сумма меньше итога | все расходы (закрытой части ещё нет) |
| 0507011 годовые на 01.01.2009–01.01.2011, квартальные 2010–2011 гг. | один лист «2.2о» / «2.2(о)» | открытая часть |
| 0507011 годовые на 01.01.2012–01.01.2022, квартальные на 01.04.2012–01.04.2022 | 2.2 — открытая часть (Рз/Пр → ЦСР → ВР); 2.4 / «ФКР» / «РАСХОДЫ_ФКР» — все расходы, только Рз/Пр | все расходы |
| 0507011 годовые с 01.01.2023, квартальные с 01.07.2022 | один лист 2.2 | открытая часть |
| 0503117 месячные на 01.01.2008–01.03.2022 | один лист «ФКР» / «Расходы ФКР» | все расходы |

Строка с кодом раздела `0000` (годовой отчёт за 2005 г., месячный на 01.03.2012) повторяет итог
расходов — исключайте её. Что дал выбранный лист, видно по сумме разделов: она равна
`v_main_totals.expense_full_estimate` (все расходы) или `expense_executed` (открытая часть).

## Витрины (`sql/views.sql`)

| Витрина | Содержание |
|---|---|
| `v_report` | отчёты с названием формы, URL и SHA-256 архива |
| `v_row` | `report_row` с наименованием (`indicator_name`) |
| `v_value` | длинная плоская таблица: одна строка — одно значение, со всеми кодами и атрибутами отчёта |
| `v_budget_row` | широкая таблица строк доходов, расходов, дефицита и источников: колонки `approved_law`, `approved_schedule`, `approved_assignments`, `executed`, `unexecuted_assignments`, `execution_pct` |
| `v_income`, `v_expense`, `v_financing` | срезы `v_budget_row` по разделу |
| `v_reserve_fund` | 0507012: НПА × распорядитель |
| `v_balance` | 0507019: актив/пассив, справка о забалансовых счетах |
| `v_financial_results` | 0507020 |
| `v_court_decisions` | 0507024 |
| `v_cash_flow` | 0507060 / 0503060 |
| `v_main_totals` | по каждому отчёту: `income_executed`, `expense_executed` (итог, как напечатан) и `expense_sheet_role` (лист-источник), `balance_executed` (результат исполнения, как напечатан), `income_minus_expense`, `expense_full_estimate` (полные расходы), `financing_executed` |

`expense_full_estimate`: если в книге напечатан только итог открытой части (ведомственная
структура месячных 0503117 2016–2021 гг.; квартальные и годовые 0507011 с отчёта за 2008 г.), полные
расходы считаются как доходы − результат исполнения (или доходы + источники, если строки
результата нет). В части месячных отчётов 2019–2022 гг. строки результата исполнения (стр. 450)
нет — `balance_executed` пуст; результат исполнения = `−financing_executed`
(`income_minus_expense` при открытой части расходов завышен).

## Примеры запросов

Больше примеров с графиками — в тетрадках [examples.ipynb](examples.ipynb) (SQL, DuckDB) и
[examples-parquet.ipynb](examples-parquet.ipynb) (pandas + pyarrow, без DuckDB).

```sql
-- Исполнение федерального бюджета по годам (годовые итоги из месячных отчётов на 1 января)
SELECT period_year, income_executed / 1e9 AS income_bn, expense_full_estimate / 1e9 AS expense_bn,
       -financing_executed / 1e9 AS balance_bn
FROM v_main_totals
WHERE publication_type = 'monthly' AND period_months = 12 AND is_latest
ORDER BY period_year;

-- НДС по месяцам 2025 г. (код дохода без главы 1 03 01000 01 0000 110)
SELECT report_date, executed / 1e9 AS bn
FROM v_income
WHERE form_code = '0503117' AND publication_type = 'monthly' AND sheet_role = 'income_no_admin' AND is_latest
  AND classification_tail = '10301000010000110' AND period_year = 2025
ORDER BY report_date;

-- Расходы по главным распорядителям за 2025 г.: роспись и исполнение
SELECT admin_code, any_value(indicator_name) AS name,
       sum(approved_schedule) / 1e9 AS schedule_bn, sum(executed) / 1e9 AS executed_bn
FROM v_expense
WHERE form_code = '0507011' AND publication_type = 'annual' AND period_year = 2025
  AND sheet_role = 'expense_by_admin' AND row_kind = 'admin'
GROUP BY admin_code ORDER BY executed_bn DESC;

-- Расходы по разделам по годовым отчётам 0507011: один лист на отчёт — с наибольшей суммой
-- разделов (все расходы, где они опубликованы, иначе открытая часть; см. «Как агрегировать»)
WITH sheets AS (
    SELECT report_id, sheet_id, sum(executed) AS total
    FROM v_expense
    WHERE form_code = '0507011' AND publication_type = 'annual' AND is_latest
      AND sheet_role = 'expense_by_function' AND row_kind = 'section' AND section_code <> '0000'
    GROUP BY ALL
),
pick AS (SELECT report_id, arg_max(sheet_id, total) AS sheet_id FROM sheets GROUP BY report_id)
SELECT v.period_year, v.section_code, v.indicator_name, v.executed / 1e9 AS executed_bn
FROM v_expense v JOIN pick USING (report_id, sheet_id)
WHERE v.row_kind = 'section' AND v.section_code <> '0000'
ORDER BY v.period_year, v.section_code;

-- Доходы и расходы по годам в долларах по среднегодовому курсу ЦБ (data/reference/, команда fx)
SELECT t.period_year, t.income_executed / f.avg_rate / 1e9 AS income_usd_bn,
       t.expense_full_estimate / f.avg_rate / 1e9 AS expense_usd_bn
FROM v_main_totals t
JOIN read_csv('data/reference/cbr_usd_rub_annual.csv') f ON f.year = t.period_year
WHERE t.publication_type = 'monthly' AND t.period_months = 12 AND t.is_latest AND f.complete
ORDER BY t.period_year;

-- Откуда взялась цифра (row_id назначается при сборке и может измениться в следующем выпуске;
-- устойчивая ссылка — архив, файл, лист, source_row_number и source_column)
SELECT r.report_date, s.sheet_name, rr.source_row_number, v.source_column, v.value, v.value_raw,
       sf.url, w.member_name
FROM report_value v
JOIN report_row rr USING (row_id)
JOIN report_sheet s USING (sheet_id)
JOIN report r ON r.report_id = rr.report_id
JOIN workbook w USING (member_id)
JOIN source_file sf ON sf.file_id = r.file_id
WHERE rr.row_id = 123456;
```

Чтение Parquet без сборки базы:

```sql
-- duckdb
CREATE VIEW report_row AS SELECT * FROM 'data/export/report_row.parquet';
-- … аналогично для остальных таблиц, затем .read sql/views.sql
```

Без DuckDB — pyarrow с выборочными колонками и фильтрами (строки отсортированы по `row_id`,
поэтому фильтр по `report_id` / диапазону `row_id` пропускает лишние группы строк файла);
пример — тетрадка [examples-parquet.ipynb](examples-parquet.ipynb):

```python
import pyarrow.parquet as pq

rows = pq.read_table("data/export/report_row.parquet",
                     columns=["row_id", "report_id", "sheet_id", "indicator_id", "row_kind", "line_code"],
                     filters=[("report_id", "in", [251]), ("row_kind", "=", "total")]).to_pandas()
```
