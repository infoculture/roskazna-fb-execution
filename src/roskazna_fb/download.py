"""Загрузка ZIP-архивов из каталога и учёт файлов.

* Уникальный ключ файла — путь на портале (``file_path``). Одна ссылка может
  встречаться в нескольких карточках каталога (разные годы фильтра).
* Локальное имя: ``data/raw/zip/<publication_type>/<basename>``. Если два разных
  пути дают одинаковое имя, к имени добавляется короткий хеш пути.
* Повторный запуск докачивает только отсутствующие файлы.
* ``data/catalog/files.csv`` — реестр: URL, локальный путь, размер, SHA-256,
  HTTP-статус, дата загрузки.
"""

from __future__ import annotations

import csv
import hashlib
import logging
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from .catalog import read_catalog
from .config import FILES_CSV, RAW_ZIP_DIR, ROOT
from .http import get_with_retry, make_session

log = logging.getLogger(__name__)

FILE_FIELDS = [
    "file_id",
    "publication_type",
    "file_path",
    "url",
    "local_path",
    "size_bytes",
    "sha256",
    "http_status",
    "content_type",
    "downloaded_at",
]


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_id_for(file_path: str) -> str:
    """Стабильный идентификатор файла — первые 12 символов SHA-1 от пути на портале."""
    return hashlib.sha1(file_path.encode("utf-8")).hexdigest()[:12]


def unique_files(catalog: list[dict]) -> "OrderedDict[str, dict]":
    """Схлопывает карточки до уникальных файлов. Тип берётся из первой карточки."""
    files: OrderedDict[str, dict] = OrderedDict()
    for row in catalog:
        files.setdefault(row["file_path"], row)
    return files


def local_name(row: dict, taken: set[str]) -> Path:
    base = unquote(PurePosixPath(row["file_path"]).name)
    rel = Path(row["publication_type"]) / base
    if str(rel) in taken:
        stem, suffix = Path(base).stem, Path(base).suffix
        rel = Path(row["publication_type"]) / f"{stem}__{file_id_for(row['file_path'])[:6]}{suffix}"
    taken.add(str(rel))
    return rel


def read_files_registry(path: Path = FILES_CSV) -> dict[str, dict]:
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["file_path"]: r for r in csv.DictReader(fh)}


def write_files_registry(rows: list[dict], path: Path = FILES_CSV) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FILE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def download_all(force: bool = False) -> list[dict]:
    catalog = read_catalog()
    registry = read_files_registry()
    session = make_session()
    taken: set[str] = set()
    out: list[dict] = []
    files = unique_files(catalog)
    for i, (file_path, row) in enumerate(files.items(), start=1):
        prev = registry.get(file_path)
        rel = Path(prev["local_path"]).relative_to("data/raw/zip") if prev and prev.get("local_path") else local_name(row, taken)
        taken.add(str(rel))
        target = RAW_ZIP_DIR / rel
        record = {
            "file_id": file_id_for(file_path),
            "publication_type": row["publication_type"],
            "file_path": file_path,
            "url": row["url"],
            # as_posix: реестр одинаков на всех ОС (на Windows str() дал бы обратные слэши)
            "local_path": target.relative_to(ROOT).as_posix(),
        }
        if target.exists() and not force and prev and prev.get("sha256"):
            record.update({k: prev[k] for k in ("size_bytes", "sha256", "http_status", "content_type", "downloaded_at")})
            out.append(record)
            continue
        log.info("[%s/%s] %s", i, len(files), file_path)
        resp = get_with_retry(session, row["url"], stream=True, timeout=300)
        record["http_status"] = resp.status_code
        record["content_type"] = resp.headers.get("content-type", "")
        record["downloaded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if resp.status_code == 200:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".part")
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(1 << 16):
                    fh.write(chunk)
            tmp.replace(target)
            record["size_bytes"] = target.stat().st_size
            record["sha256"] = sha256_of(target)
        else:
            log.warning("HTTP %s for %s", resp.status_code, row["url"])
            record["size_bytes"] = ""
            record["sha256"] = ""
        out.append(record)
        # Промежуточное сохранение реестра, чтобы прерванная загрузка не терялась.
        if i % 20 == 0:
            write_files_registry(out + [r for fp, r in registry.items() if fp not in {o["file_path"] for o in out}])
    write_files_registry(out)
    return out
