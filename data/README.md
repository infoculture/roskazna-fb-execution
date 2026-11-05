# Данные

| Каталог | В git | Содержание | Как получить |
|---|---|---|---|
| `catalog/` | да | реестры каталога, архивов, файлов и листов (CSV, UTF-8) | `catalog`, `download`, `extract`, `profile` |
| `raw/zip/<тип>/` | да (Git LFS) | исходные ZIP-архивы портала: `annual/`, `quarterly/`, `monthly/`, `operational/` | `download` |
| `raw/extracted/<file_id>/` | нет | распакованные книги | `extract` |
| `db/roskazna_fb.duckdb` | нет | база DuckDB с витринами | `build` |
| `export/<таблица>.parquet` | да (Git LFS) | все таблицы базы в Parquet (zstd) | `export` |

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

Таблицы базы описаны в [../docs/database.md](../docs/database.md).
