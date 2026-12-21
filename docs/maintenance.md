# Сопровождение

## Окружение

```bash
uv sync --extra dev           # или: python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest    # модульные тесты разбора кодов, значений и иерархии
```

Нужны Python ≥ 3.11 и, для одной повреждённой книги, LibreOffice (`soffice`) в `PATH`.

## Обновление данных

Шаги идемпотентны: повторный запуск докачивает только новые архивы.

```bash
python -m roskazna_fb catalog     # 1. каталог → data/catalog/catalog.csv (~5 мин, ~170 запросов)
python -m roskazna_fb download    # 2. новые ZIP → data/raw/zip/<тип>/, data/catalog/files.csv
python -m roskazna_fb extract     # 3. распаковка → data/raw/extracted/, data/catalog/members.csv
python -m roskazna_fb profile     # 4. профиль листов → data/catalog/sheets.csv
python -m roskazna_fb build       # 5. база → data/db/roskazna_fb.duckdb
python -m roskazna_fb export      # 6. Parquet → data/export/
python -m roskazna_fb qa          # 7. отчёт о качестве → docs/qa-report.md
```

После обновления данных пересчитайте тетрадку с примерами (графики сохраняются в файле):

```bash
uv sync --extra notebook
uv run jupyter nbconvert --to notebook --execute --inplace docs/examples.ipynb
uv run jupyter nbconvert --to notebook --execute --inplace docs/examples-parquet.ipynb
```

или всё сразу: `python -m roskazna_fb all`.

Курс доллара ЦБ РФ для пересчёта сумм в доллары обновляется отдельно (в `all` не входит):
`python -m roskazna_fb fx` загружает дневной ряд с сайта ЦБ (один запрос) и пересчитывает
среднегодовые курсы в `data/reference/` (описание — [data/README.md](../data/README.md)).

Если портал недоступен из сети (403 от WAF, таймауты), задайте прокси:
`ROSKAZNA_PROXY=socks5h://127.0.0.1:1080`. Не уменьшайте `REQUEST_INTERVAL` в `config.py`.

После обновления проверьте `docs/qa-report.md`: новые отчёты должны появиться в таблице
покрытия, а сверка итогов на 1 января — сойтись.

## Устройство кода

| Модуль | Назначение |
|---|---|
| `config.py` | пути, URL, фильтры портала, интервал запросов |
| `http.py` | сессия requests: CA-бандл с сертификатами Минцифры, прокси, повторы |
| `catalog.py` | обход Livewire-каталога (`filter_type`, `filter_year`, `page`) |
| `download.py` | загрузка архивов, реестр `files.csv` (SHA-256) |
| `extract.py` | распаковка (CP866-имена, вложенные архивы), определение формата по сигнатуре |
| `workbook.py` | чтение XLS/XLSX/XLSB в единую структуру; merged-ячейки; расшифровка VelvetSweatshop; LibreOffice для повреждённых XLS |
| `tables.py` | универсальный разбор таблицы: строка нумерации граф, шапка, роли колонок, строки, коды |
| `forms.py` | правила форм: код формы, дата, единицы, разделы и роли листов, правила показателей |
| `hierarchy.py` | `row_kind` и `is_leaf` |
| `legacy_pdf.py` | PDF-сводки 1997–2004 гг. |
| `build.py` | параллельный разбор архивов и запись в DuckDB, экспорт Parquet |
| `reference.py` | справочники: типы публикаций, формы, роли листов, показатели |
| `qa.py` | отчёт о качестве |
| `profile.py` | профиль листов для исследования новых макетов |

## Если появился новый макет

1. `python -m roskazna_fb profile` и посмотрите `data/catalog/sheets.csv` (имя листа,
   размер, коды форм и единицы в шапке).
2. Проверьте, как разобран лист: `report_sheet.parser` (`no_layout`, `empty` — проблема),
   `report_column` (роль и показатель каждой колонки).
3. Чаще всего достаточно:
   * нового синонима в `tables.classify_header` (роль колонки по тексту шапки);
   * нового правила в `DEFAULT_MEASURE_RULES` или `forms.*_RULES` (показатель по шапке);
   * нового шаблона в `forms.sheet_section` / `sheet_role` (раздел и роль листа по имени);
   * нового показателя в `reference.MEASURES`.
4. Добавьте тест в `tests/` и пересоберите базу; сверьте `docs/qa-report.md`.

## Хранение в git

* `data/raw/zip/` и `data/export/*.parquet` — через Git LFS (`.gitattributes`).
* `data/raw/extracted/`, `data/db/`, `data/.cache/`, `logs/` — не хранятся (воспроизводятся).
* `data/catalog/*.csv` — обычные файлы: реестры с SHA-256 для контроля изменений на портале.

## Изменения на портале

Портал может заменить файл по тому же адресу или переименовать архив. `download` не
перекачивает существующие файлы; для проверки используйте `--force` и сравните SHA-256 в
`files.csv` (git diff покажет изменённые строки).
