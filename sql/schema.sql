-- Схема базы данных «Исполнение федерального бюджета РФ (Федеральное казначейство)».
-- СУБД: DuckDB. Типы совместимы с PostgreSQL (кроме BOOLEAN/JSON-хранения в VARCHAR).
--
-- Слои:
--   1. Справочники:    publication_type, form, sheet_role, measure
--   2. Происхождение:  catalog_card → source_file → workbook → report → report_sheet → report_column
--   3. Факты:          report_row (строка печатной формы) → report_value (значение показателя),
--                      indicator (справочник наименований строк)
--   4. Витрины:        v_* (sql/views.sql)
--
-- У больших таблиц фактов (report_row — 6,4 млн строк, report_value — 15,6 млн) ограничения
-- PRIMARY KEY / FOREIGN KEY не объявлены: DuckDB строит для них индексы ART, которые
-- занимали ≈ 0,9 ГБ из 1,5 ГБ файла базы. Ключи этих таблиц — логические (указаны в
-- комментариях); их уникальность и ссылочная целостность проверяются в qa-report
-- (раздел «Целостность ключей»).
--
-- Денежные значения report_value.value приведены к рублям (умножены на report_sheet.unit_multiplier);
-- исходное содержимое ячейки, если это был текст, — в report_value.value_raw.

------------------------------------------------------------------------------
-- 1. Справочники
------------------------------------------------------------------------------

CREATE TABLE publication_type (
    publication_type     VARCHAR PRIMARY KEY,   -- annual | quarterly | monthly | operational
    filter_id            INTEGER,               -- значение фильтра «Тип» на портале (43–46)
    name_ru              VARCHAR NOT NULL,
    description          VARCHAR
);

CREATE TABLE form (
    form_code            VARCHAR PRIMARY KEY,   -- 0503117, 0507011, ..., operational, legacy, legacy_pdf
    name_ru              VARCHAR NOT NULL,
    description          VARCHAR,
    legal_basis          VARCHAR
);

CREATE TABLE sheet_role (
    sheet_role           VARCHAR PRIMARY KEY,   -- income_by_admin, expense_by_function, ...
    section              VARCHAR NOT NULL,      -- income | expense | financing | summary | balance | ...
    name_ru              VARCHAR NOT NULL,
    description          VARCHAR
);

CREATE TABLE measure (
    measure_code         VARCHAR PRIMARY KEY,   -- executed, approved_law, ...
    name_ru              VARCHAR NOT NULL,
    unit                 VARCHAR NOT NULL,      -- RUB | PCT | COUNT
    description          VARCHAR
);

------------------------------------------------------------------------------
-- 2. Происхождение
------------------------------------------------------------------------------

-- ZIP-архив на портале.
CREATE TABLE source_file (
    file_id              VARCHAR PRIMARY KEY,   -- sha1(file_path)[:12]
    publication_type     VARCHAR NOT NULL REFERENCES publication_type(publication_type),
    file_path            VARCHAR NOT NULL,      -- путь на портале (storage/page-files/... или uploads/migrate/...)
    url                  VARCHAR NOT NULL,
    local_path           VARCHAR,               -- data/raw/zip/<type>/<name>.zip
    size_bytes           BIGINT,
    sha256               VARCHAR,
    http_status          INTEGER,
    downloaded_at        TIMESTAMP
);

-- Карточка каталога (тип × год фильтра × позиция). Один файл может быть в нескольких карточках.
CREATE TABLE catalog_card (
    card_id              INTEGER PRIMARY KEY,
    publication_type     VARCHAR NOT NULL REFERENCES publication_type(publication_type),
    filter_year          INTEGER NOT NULL,
    page                 INTEGER NOT NULL,
    position             INTEGER NOT NULL,
    card_title           VARCHAR,               -- «На 1 июня 2026», «2025 год»
    card_report_date     DATE,                  -- дата среза, распознанная из заголовка карточки
    file_id              VARCHAR NOT NULL REFERENCES source_file(file_id),
    published_at_raw     VARCHAR,               -- дата публикации, как показана на портале
    published_at         TIMESTAMP,
    retrieved_at         TIMESTAMP
);

-- Файл внутри архива (книга Excel, PDF, вложенный архив).
CREATE TABLE workbook (
    member_id            VARCHAR PRIMARY KEY,   -- <file_id>:<index>[:<index>]
    file_id              VARCHAR NOT NULL REFERENCES source_file(file_id),
    parent_member_id     VARCHAR,               -- для членов вложенных архивов
    member_name          VARCHAR NOT NULL,      -- имя в ZIP (CP866 → Unicode)
    member_name_raw      VARCHAR,               -- имя, как его показывает zipfile (CP437)
    name_encoding        VARCHAR,
    detected_format      VARCHAR,               -- xls | xlsx | xlsb | pdf | rar | ...
    size_bytes           BIGINT,
    sha256               VARCHAR,
    zip_datetime         TIMESTAMP,
    local_path           VARCHAR,               -- data/raw/extracted/<file_id>/...
    parse_status         VARCHAR,               -- parsed | skipped | error
    parse_message        VARCHAR
);

-- Отчёт: одна форма одного архива на одну отчётную дату.
-- В 2005–2008 гг. форма 0507011 разбита на несколько книг — они входят в один отчёт.
CREATE TABLE report (
    report_id            INTEGER PRIMARY KEY,
    file_id              VARCHAR NOT NULL REFERENCES source_file(file_id),
    publication_type     VARCHAR NOT NULL REFERENCES publication_type(publication_type),
    form_code            VARCHAR NOT NULL REFERENCES form(form_code),
    report_date          DATE NOT NULL,         -- дата среза «на 1 число»
    period_year          INTEGER NOT NULL,      -- финансовый год данных (для 1 января — предыдущий)
    period_months        INTEGER NOT NULL,      -- месяцев с начала года (12 — годовые итоги)
    report_date_source   VARCHAR NOT NULL,      -- header | member_name | file_name | card_title
    header_report_date   DATE,                  -- дата из шапки книги
    member_report_date   DATE,                  -- дата из имени книги в архиве
    file_report_date     DATE,                  -- дата из имени архива
    card_report_date     DATE,                  -- дата из заголовка карточки каталога
    published_at         TIMESTAMP,             -- дата публикации на портале (как показана)
    is_latest            BOOLEAN,               -- последний по публикации отчёт для (тип, форма, дата)
    n_sheets             INTEGER,
    n_rows               INTEGER,
    quality_flags        VARCHAR                -- признаки качества через «;» (docs/data-quality.md)
);

-- Лист книги, входящий в отчёт.
CREATE TABLE report_sheet (
    sheet_id             INTEGER PRIMARY KEY,
    report_id            INTEGER NOT NULL REFERENCES report(report_id),
    member_id            VARCHAR NOT NULL REFERENCES workbook(member_id),
    sheet_index          INTEGER NOT NULL,
    sheet_name           VARCHAR NOT NULL,
    section              VARCHAR,               -- income | expense | financing | ...
    sheet_role           VARCHAR REFERENCES sheet_role(sheet_role),
    title                VARCHAR,               -- текст титула над таблицей
    unit_raw             VARCHAR,               -- «руб. (ОКЕИ 383)», «тыс. руб.»
    unit_multiplier      INTEGER NOT NULL,      -- множитель к рублям
    unit_source          VARCHAR NOT NULL,      -- sheet | workbook (из титула другого листа книги) | assumed
    header_first_row     INTEGER,
    header_last_row      INTEGER,
    numbering_row        INTEGER,               -- строка нумерации граф 1 | 2 | 3 …
    data_first_row       INTEGER,
    nrows                INTEGER,               -- физическое число строк листа
    ncols                INTEGER,
    rows_parsed          INTEGER,               -- строк записано в report_row
    parser               VARCHAR NOT NULL,      -- table | list | pdf | no_layout | empty
    header_report_date   DATE
);

-- Колонка листа: текст шапки и назначенная роль.
CREATE TABLE report_column (
    sheet_id             INTEGER NOT NULL REFERENCES report_sheet(sheet_id),
    source_column        VARCHAR NOT NULL,      -- буква колонки Excel
    column_number        VARCHAR,               -- номер графы в строке нумерации
    header_text          VARCHAR,               -- нормализованный текст шапки
    role                 VARCHAR NOT NULL,      -- name | line_code | admin_code | ... | measure | attribute | ignore
    measure_code         VARCHAR REFERENCES measure(measure_code),
    PRIMARY KEY (sheet_id, source_column)
);

------------------------------------------------------------------------------
-- 3. Факты
------------------------------------------------------------------------------

-- Наименование показателя (строки формы). 46 тыс. различных наименований повторяются
-- в 6,4 млн строк; справочник вместо текста в каждой строке уменьшает базу на ≈ 0,3 ГБ.
CREATE TABLE indicator (
    indicator_id         INTEGER PRIMARY KEY,
    indicator_name       VARCHAR NOT NULL        -- наименование без переносов и лишних пробелов
);

-- Строка печатной формы: итог, раздел, группа или детализация.
-- Логический ключ: row_id. Ссылки: report_id → report, sheet_id → report_sheet,
-- indicator_id → indicator (ограничения не объявлены, см. начало файла).
CREATE TABLE report_row (
    row_id               BIGINT NOT NULL,       -- уникален (проверяется в qa-report)
    report_id            INTEGER NOT NULL,
    sheet_id             INTEGER NOT NULL,
    section              VARCHAR NOT NULL,      -- раздел строки: income | expense | deficit | financing | ... (обычно = раздел листа)
    source_row_number    INTEGER NOT NULL,      -- номер строки Excel (1-based) / порядковый номер в PDF
    row_order            INTEGER NOT NULL,      -- порядок строки на листе
    indicator_id         INTEGER,               -- наименование показателя → indicator (NULL — строка без наименования)
    line_code            VARCHAR,               -- код строки формы (010, 200, 450 …)
    admin_code           VARCHAR,               -- глава: главный администратор / распорядитель (3 знака)
    classification_code  VARCHAR,               -- полный код: КБК дохода/источника (20), расхода (17/20), код по БК
    classification_tail  VARCHAR,               -- код дохода/источника без главы (17 знаков)
    section_code         VARCHAR,               -- раздел/подраздел (Рз/Пр, ФКР; 4 знака)
    target_code          VARCHAR,               -- целевая статья (ЦСР: 7 знаков до 2014 г., 10 — после)
    expense_type_code    VARCHAR,               -- вид расходов (ВР, 3 знака)
    kosgu_code           VARCHAR,               -- КОСГУ / ЭКР
    code_raw             VARCHAR,               -- исходные значения кодовых колонок через « | »
    is_total_marker      BOOLEAN NOT NULL,      -- в кодовой колонке стоит x/х
    row_kind             VARCHAR NOT NULL,      -- total | heading | unnamed | admin | kbk_group | kbk_subgroup | kbk_article | kbk_subarticle | kbk_subtype | section | subsection | target | expense_type_group | expense_type_group_np | expense_type | kosgu | line | group
    is_leaf              BOOLEAN NOT NULL,      -- следующая строка листа не является потомком (эвристика)
    attributes           VARCHAR                -- JSON: текстовые колонки (НПА в 0507012, № п/п)
);

-- Значение показателя.
-- Логический ключ: (row_id, source_column). Ссылки: row_id → report_row,
-- measure_code → measure (ограничения не объявлены, см. начало файла).
CREATE TABLE report_value (
    row_id               BIGINT NOT NULL,
    source_column        VARCHAR NOT NULL,      -- буква колонки Excel
    measure_code         VARCHAR,               -- показатель → measure; NULL — колонка не распознана
    value                DECIMAL(38, 6),        -- рубли (× unit_multiplier) / проценты / штуки
    value_raw            VARCHAR                -- исходный текст ячейки, если это была строка
);
