"""Пути и константы проекта."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CERTS_DIR = ROOT / "certs"
DATA_DIR = ROOT / "data"
CATALOG_DIR = DATA_DIR / "catalog"
RAW_DIR = DATA_DIR / "raw"
RAW_ZIP_DIR = RAW_DIR / "zip"
EXTRACTED_DIR = RAW_DIR / "extracted"
DB_DIR = DATA_DIR / "db"
EXPORT_DIR = DATA_DIR / "export"
REFERENCE_DIR = DATA_DIR / "reference"
FX_DAILY_CSV = REFERENCE_DIR / "cbr_usd_rub_daily.csv"
FX_ANNUAL_CSV = REFERENCE_DIR / "cbr_usd_rub_annual.csv"

CATALOG_CSV = CATALOG_DIR / "catalog.csv"
FILES_CSV = CATALOG_DIR / "files.csv"
MEMBERS_CSV = CATALOG_DIR / "members.csv"
DB_PATH = DB_DIR / "roskazna_fb.duckdb"

BASE_URL = "https://roskazna.gov.ru"
CATALOG_URL = f"{BASE_URL}/ispolnenie-byudzhetov/federalnyj-byudzhet/"

# Внутренние значения фильтра «Тип» веб-интерфейса (не документированный API).
PUBLICATION_TYPES = {
    43: ("annual", "годовой"),
    44: ("quarterly", "квартальный"),
    45: ("monthly", "ежемесячный"),
    46: ("operational", "оперативный"),
}

USER_AGENT = "Mozilla/5.0 (compatible; roskazna-fb-execution/0.1; open data research)"

# Минимальный интервал между запросами к порталу, секунды.
REQUEST_INTERVAL = 2.0
