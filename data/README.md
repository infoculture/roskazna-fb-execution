# Данные

| Каталог | В git | Содержание | Как получить |
|---|---|---|---|
| `catalog/` | да | реестры каталога, архивов, файлов и листов (CSV, UTF-8) | `catalog`, `download`, `extract`, `profile` |
| `raw/zip/<тип>/` | да (Git LFS) | исходные ZIP-архивы портала: `annual/`, `quarterly/`, `monthly/`, `operational/` | `download` |
| `raw/extracted/<file_id>/` | нет | распакованные книги | `extract` |
| `db/roskazna_fb.duckdb` | нет | база DuckDB с витринами | `build` |
| `export/<таблица>.parquet` | да (Git LFS) | все таблицы базы в Parquet (zstd) | `export` |
| `reference/` | да | справочные ряды: официальный курс доллара ЦБ РФ (CSV, UTF-8) | `fx` |

## `catalog/catalog.csv` — карточки каталога

| Колонка | Содержание |
|---|---|
| `publication_type_id` | значение фильтра «Тип» на портале (43–46) |
| `publication_type` | annual / quarterly / monthly / operational |
| `filter_year`, `page`, `position` | год фильтра, страница, позиция карточки |
| `card_title` | заголовок карточки («на 1 июня 2026», «2025 год») |
| `file_path`, `url` | путь к архиву на портале и полный URL |
| `published_at_raw`, `published_at` | дата публикации, как показана, и в ISO |
| `retrieved_at` | время обхода каталога (UTC) |

## `catalog/files.csv` — архивы

`file_id` (sha1 пути, 12 знаков), `publication_type`, `file_path`, `url`, `local_path`,
`size_bytes`, `sha256`, `http_status`, `content_type`, `downloaded_at`.

## `catalog/members.csv` — файлы в архивах

`member_id` (`<file_id>:<n>`), `file_id`, `parent_member_id` (вложенные архивы),
`member_index`, `member_name` (декодированное имя), `member_name_raw` (как в zipfile),
`name_encoding` (cp866 / utf-8 / unicode-extra), `extension`, `detected_format`
(по сигнатуре: xls, xlsx, xlsb, pdf, rar), `size_bytes`, `sha256`, `zip_datetime`, `local_path`.

## `catalog/sheets.csv` — профиль листов

`member_id`, `file_id`, `member_name`, `sheet_index`, `sheet_name`, `hidden`, `nrows`, `ncols`,
`last_nonempty_row`, `form_codes` (коды форм в шапке), `header_dates`, `unit_hint`,
`head_text` (начало текста листа). Используется для исследования новых макетов.

## `reference/cbr_usd_rub_*.csv` — курс доллара ЦБ РФ

Источник — XML-сервис ЦБ РФ «Динамика официального курса» (`https://www.cbr.ru/scripts/XML_dynamic.asp`,
доллар США — код `R01235`); обновление — `python -m roskazna_fb fx`. Курс до 01.01.1998 — в
неденоминированных рублях (5 960 руб. за доллар на 30.12.1997), как и суммы отчётов за 1997 год.

`cbr_usd_rub_daily.csv` — официальный курс на дату, с которой он действует:

| Колонка | Содержание |
|---|---|
| `date` | дата, с которой действует курс (ряд с 03.12.1996 — чтобы был известен курс на 1 января 1997 г.) |
| `rate` | рублей за 1 доллар, как опубликовано ЦБ |

`cbr_usd_rub_annual.csv` — среднегодовые курсы, 1997 год – текущий:

| Колонка | Содержание |
|---|---|
| `year` | год |
| `avg_rate` | среднегодовой курс — среднее по календарным дням: на каждый день берётся действующий в этот день курс (в выходные — установленный накануне); так считаются средние курсы, которые публикует ЦБ (85,2466 за 2023 г., 92,5652 за 2024 г.). Им пересчитаны суммы долларовой инфографики |
| `avg_rate_setting_dates` | простое среднее по датам установления курса — для сравнения (с 1998 г. расходится с `avg_rate` не больше чем на 0,6 руб.) |
| `days`, `setting_dates` | число календарных дней в расчёте и дат установления курса |
| `complete` | `true` — год целиком; `false` — текущий год, посчитанный по дату выгрузки |

Таблицы базы описаны в [../docs/database.md](../docs/database.md).
