# Исполнение федерального бюджета РФ: отчёты Федерального казначейства

Полный архив отчётов Федерального казначейства об исполнении федерального бюджета
с портала <https://roskazna.gov.ru/ispolnenie-byudzhetov/federalnyj-byudzhet/>,
разобранный в единую базу данных.

* **505 архивов** (479 МБ) — все публикации каталога на 05.11.2026: годовые (итоги
  2005–2025 гг.), квартальные (2010–2026), ежемесячные (1997–2026), оперативные (2010–2022).
* **677 отчётов, 2 914 таблиц листов, 6,3 млн строк форм, 15,5 млн значений** в DuckDB и Parquet.
* Формы 0503117, 0507011, 0507012, 0507019, 0507020, 0507024, 0507060, исторические
  макеты 1997–2007 гг., оперативный отчёт и прочие формы 2006–2013 гг.
* Каждое значение прослеживается до архива, файла, листа, строки и колонки Excel.

Описание источника и аналитическая карточка — в базе знаний «Открытые госфинансы»:
<https://infoculture.github.io/finguide/data-sources/federal/roskazna-federal-budget-execution>.

## Быстрый старт

Parquet-выгрузка лежит в `data/export/` (Git LFS). Запрос без сборки:

```bash
duckdb -c "
SELECT r.period_year, round(v.value / 1e12, 2) AS income_trn
FROM 'data/export/report.parquet' r
JOIN 'data/export/report_sheet.parquet' s USING (report_id)
JOIN 'data/export/report_row.parquet' rr USING (sheet_id)
JOIN 'data/export/report_value.parquet' v USING (row_id)
WHERE r.publication_type = 'monthly' AND r.form_code = '0503117' AND r.period_months = 12 AND r.is_latest
  AND s.sheet_role = 'income_no_admin' AND rr.row_kind = 'total' AND rr.line_code = '010'
  AND v.measure_code = 'executed'
ORDER BY 1"
```

(доходы федерального бюджета по годам, трлн руб.: 2008 — 9,27 … 2025 — 37,28)

Примеры запросов, сравнений и графиков — две тетрадки Jupyter (сохранены с результатами;
зависимости — `uv sync --extra notebook`):

* [docs/examples.ipynb](docs/examples.ipynb) — SQL и витрины `v_*` через DuckDB (база или Parquet);
* [docs/examples-parquet.ipynb](docs/examples-parquet.ipynb) — только pandas + pyarrow поверх
  `data/export/*.parquet`, без DuckDB.

Открыть тетрадки интерактивно — JupyterLab в папке `docs/` (зависимости extra `notebook` uv
поставит сам при первом запуске):

```bash
make lab                                      # JupyterLab, http://localhost:8888
make lab LAB_ARGS="--port 8890 --no-browser"  # другие параметры JupyterLab
```

Полная база с витринами:

```bash
uv sync                                   # зависимости (Python ≥ 3.11)
uv run python -m roskazna_fb build        # data/raw/zip → data/db/roskazna_fb.duckdb (~5–10 мин)
duckdb data/db/roskazna_fb.duckdb -c "SELECT * FROM v_main_totals WHERE is_latest ORDER BY report_date DESC LIMIT 12"
```

`build` использует распакованные книги: если `data/raw/extracted/` нет, сначала выполните
`uv run python -m roskazna_fb extract`.

## Структура репозитория

```
├── src/roskazna_fb/          конвейер: каталог → загрузка → распаковка → разбор → БД
├── sql/
│   ├── schema.sql            DDL базы
│   ├── views.sql             витрины v_*
│   └── qa_leaf_sums.sql      контроль иерархии
├── data/
│   ├── catalog/              реестры: catalog.csv (карточки), files.csv (архивы, SHA-256),
│   │                         members.csv (файлы в архивах), sheets.csv (профиль листов)
│   ├── raw/zip/<тип>/        исходные архивы портала (Git LFS)
│   ├── raw/extracted/        распакованные книги (не в git, `extract`)
│   ├── db/                   DuckDB (не в git, `build`)
│   ├── export/               Parquet-копия всех таблиц (Git LFS, `export`)
│   └── reference/            курс доллара ЦБ РФ: дневной и среднегодовой (`fx`)
├── docs/
│   ├── source.md             источник: каталог, доступ, TLS, аномалии
│   ├── database.md           схема БД, поля, иерархия, правила агрегирования, примеры
│   ├── examples.ipynb        тетрадка Jupyter: SQL-запросы, сравнения, визуализации (DuckDB)
│   ├── examples-parquet.ipynb  тетрадка Jupyter: pandas + pyarrow поверх Parquet, без DuckDB
│   ├── forms/                описание каждой формы и макетов по годам
│   ├── data-quality.md       признаки качества и особенности данных
│   ├── qa-report.md          автоматический отчёт о полноте и сверках
│   └── maintenance.md        обновление данных и доработка разбора
├── certs/                    сертификаты УЦ Минцифры для проверки TLS
├── tests/                    тесты разбора кодов, значений, иерархии
└── Makefile                  make lab — JupyterLab с тетрадками docs/
```

## Конвейер

```bash
python -m roskazna_fb catalog    # обход каталога (4 типа × годы × страницы)
python -m roskazna_fb download   # загрузка новых архивов
python -m roskazna_fb extract    # распаковка, реестр файлов
python -m roskazna_fb profile    # профиль листов
python -m roskazna_fb build      # разбор и сборка DuckDB
python -m roskazna_fb export     # Parquet
python -m roskazna_fb qa         # docs/qa-report.md
python -m roskazna_fb all        # всё подряд
python -m roskazna_fb fx         # курс доллара ЦБ РФ → data/reference/ (для пересчёта в доллары)
```

Запросы к порталу — не чаще раза в 2 секунды, TLS проверяется (см. `certs/README.md`).
Если портал недоступен из вашей сети: `ROSKAZNA_PROXY=socks5h://host:port`.

## Модель данных (кратко)

```
source_file (ZIP) → workbook (файл в ZIP) → report (форма × дата) → report_sheet (лист)
                                                                   → report_row (строка формы)
                                                                      → report_value (значение графы)
```

* Строка формы хранит наименование, код строки и коды классификации по сегментам
  (`admin_code`, `classification_code`, `section_code`, `target_code`, `expense_type_code`,
  `kosgu_code`), раздел (`section`), уровень (`row_kind`) и признак листа (`is_leaf`).
* Значение — показатель (`measure_code`: `executed`, `approved_law`, `approved_schedule`, …)
  в рублях.
* Витрины: `v_main_totals` (итоги каждого отчёта), `v_income`, `v_expense`, `v_financing`,
  `v_balance`, `v_financial_results`, `v_court_decisions`, `v_cash_flow`, `v_reserve_fund`,
  `v_value`.

Подробно — [docs/database.md](docs/database.md), примеры — [docs/examples.ipynb](docs/examples.ipynb)
и [docs/examples-parquet.ipynb](docs/examples-parquet.ipynb).

## Важно при анализе

* Формы печатают итоги и детализацию вместе — не складывайте все строки
  (правила — в docs/database.md, «Как агрегировать»).
* Разделы расходов 0507011 за 2011–2021 гг. есть на двух листах (2.2 — открытая часть, 2.4 — все
  расходы): для сумм по разделам берите один лист на отчёт.
* Отчёт на 1 января — итоги предыдущего года (`period_months = 12`).
* Расходы в 0507011 начиная с отчёта за 2008 г. — открытая часть (меньше общего итога на 0,8–11 трлн руб.);
  полные расходы — `v_main_totals.expense_full_estimate`.
* 1997 г. — неденоминированные рубли; 1997–2004 гг. — только агрегаты из PDF.
* Для дублей на одну дату используйте `report.is_latest`.

## Лицензия и источник

Данные — официальная публикация Федерального казначейства; явные условия повторного
использования на портале не указаны. При использовании ссылайтесь на источник
(`source_file.url`). Лицензия на код репозитория пока не выбрана.
