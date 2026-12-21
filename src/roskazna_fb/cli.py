"""Командная строка конвейера.

    python -m roskazna_fb catalog    # обойти каталог → data/catalog/catalog.csv
    python -m roskazna_fb download   # скачать ZIP → data/raw/zip, data/catalog/files.csv
    python -m roskazna_fb extract    # распаковать → data/raw/extracted, data/catalog/members.csv
    python -m roskazna_fb profile    # профиль книг/листов → data/catalog/sheets.csv
    python -m roskazna_fb build      # разобрать книги и собрать БД → data/db/roskazna_fb.duckdb
    python -m roskazna_fb export     # выгрузить таблицы БД в Parquet → data/export/
    python -m roskazna_fb qa         # отчёт о качестве → docs/qa-report.md
    python -m roskazna_fb all        # всё по порядку (без fx)
    python -m roskazna_fb fx         # курс доллара ЦБ РФ → data/reference/cbr_usd_rub_*.csv
"""

from __future__ import annotations

import argparse
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="roskazna_fb", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["catalog", "download", "extract", "profile", "build", "export", "qa", "all", "fx"])
    parser.add_argument("--force", action="store_true", help="перекачать уже скачанные файлы")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    steps = [args.command] if args.command != "all" else ["catalog", "download", "extract", "profile", "build", "export", "qa"]
    for step in steps:
        if step == "catalog":
            from . import catalog

            cards = catalog.crawl()
            catalog.write_catalog(cards)
            logging.info("catalog: %s cards", len(cards))
        elif step == "download":
            from . import download

            rows = download.download_all(force=args.force)
            logging.info("download: %s files", len(rows))
        elif step == "extract":
            from . import extract

            rows = extract.extract_all()
            logging.info("extract: %s members", len(rows))
        elif step == "profile":
            from . import profile

            rows = profile.profile_all()
            logging.info("profile: %s sheets", len(rows))
        elif step == "build":
            from . import build

            build.build_database()
        elif step == "export":
            from . import build

            build.export_parquet()
        elif step == "qa":
            from . import qa

            qa.build_report()
        elif step == "fx":
            from . import fx

            annual = fx.update()
            logging.info("fx: %s years of average USD rates", len(annual))
    return 0


if __name__ == "__main__":
    sys.exit(main())
