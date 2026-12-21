"""Распаковка ZIP-архивов и реестр вложенных файлов.

Особенности архивов Казначейства:

* русские имена членов записаны в CP866 без флага UTF-8 (бит 0x800), поэтому
  ``zipfile`` по умолчанию показывает их как CP437-«кракозябры»;
* встречаются вложенные архивы — они распаковываются рекурсивно;
* формат члена определяется по сигнатуре, а не только по расширению.

Члены распаковываются в ``data/raw/extracted/<file_id>/``; реестр —
``data/catalog/members.csv``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import zipfile
from pathlib import Path, PurePosixPath

from .config import EXTRACTED_DIR, FILES_CSV, MEMBERS_CSV, ROOT

log = logging.getLogger(__name__)

MEMBER_FIELDS = [
    "member_id",
    "file_id",
    "parent_member_id",
    "member_index",
    "member_name",
    "member_name_raw",
    "name_encoding",
    "extension",
    "detected_format",
    "size_bytes",
    "sha256",
    "zip_datetime",
    "local_path",
]


def decode_member_name(info: zipfile.ZipInfo) -> tuple[str, str]:
    """Возвращает (читаемое имя, использованная кодировка)."""
    if info.flag_bits & 0x800:
        return info.filename, "utf-8"
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        # Имя уже декодировано из Unicode Path Extra Field (0x7075).
        return info.filename, "unicode-extra"
    for enc in ("cp866", "cp1251"):
        try:
            name = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        return name, enc
    return info.filename, "cp437"


def sniff_format(data: bytes, name: str) -> str:
    head = data[:8]
    ext = PurePosixPath(name).suffix.lower()
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        # OLE2: XLS (BIFF5/8) или DOC.
        if b"W\x00o\x00r\x00k\x00b\x00o\x00o\x00k" in data[:1 << 16] or b"B\x00o\x00o\x00k" in data[:1 << 16] or ext == ".xls":
            return "xls"
        if ext == ".doc":
            return "doc"
        return "ole2"
    if head.startswith(b"PK\x03\x04"):
        if ext == ".xlsb":
            return "xlsb"
        if ext in (".xlsx", ".xlsm"):
            return "xlsx"
        if ext == ".docx":
            return "docx"
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
        except zipfile.BadZipFile:
            return "zip-broken"
        if "xl/workbook.bin" in names:
            return "xlsb"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
        if any(n.startswith("word/") for n in names):
            return "docx"
        return "zip"
    if head.startswith(b"Rar!"):
        return "rar"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if data[:4] in (b"\x09\x08\x10\x00", b"\x09\x04\x06\x00", b"\x09\x02\x06\x00", b"\x09\x00\x04\x00"):
        return "xls"  # BIFF2–BIFF4 без OLE-контейнера
    lowered = data[:2048].lower()
    if b"<html" in lowered or b"<table" in lowered:
        return "html"
    if b"<?xml" in lowered and b"workbook" in lowered:
        return "xml-spreadsheet"
    return ext.lstrip(".") or "unknown"


def _safe_relpath(name: str) -> Path:
    parts = [p for p in PurePosixPath(name.replace("\\", "/")).parts if p not in ("", ".", "..", "/")]
    return Path(*parts) if parts else Path("unnamed")


def _walk_zip(data: bytes, file_id: str, out_dir: Path, parent: str, prefix: str, rows: list[dict]) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        bad = archive.testzip()
        if bad:
            log.warning("CRC error in %s member %s", file_id, bad)
        for idx, info in enumerate(archive.infolist()):
            if info.is_dir():
                continue
            name, enc = decode_member_name(info)
            payload = archive.read(info)
            fmt = sniff_format(payload, name)
            member_id = f"{file_id}:{prefix}{idx}"
            rel = _safe_relpath(name)
            target = out_dir / prefix.replace(":", "/") / rel if prefix else out_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            rows.append(
                {
                    "member_id": member_id,
                    "file_id": file_id,
                    "parent_member_id": parent,
                    "member_index": idx,
                    "member_name": name,
                    "member_name_raw": info.filename,
                    "name_encoding": enc,
                    "extension": PurePosixPath(name).suffix.lower(),
                    "detected_format": fmt,
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "zip_datetime": "%04d-%02d-%02dT%02d:%02d:%02d" % info.date_time,
                    "local_path": target.relative_to(ROOT).as_posix(),
                }
            )
            if fmt == "zip":
                _walk_zip(payload, file_id, out_dir, member_id, f"{prefix}{idx}:", rows)


def extract_all() -> list[dict]:
    with open(FILES_CSV, newline="", encoding="utf-8") as fh:
        files = [r for r in csv.DictReader(fh) if r.get("sha256")]
    rows: list[dict] = []
    for f in files:
        path = ROOT / f["local_path"]
        data = path.read_bytes()
        out_dir = EXTRACTED_DIR / f["file_id"]
        if sniff_format(data, path.name) not in ("zip", "xlsx", "docx"):
            # Архив оказался не ZIP (например, сразу XLS) — регистрируем как есть.
            fmt = sniff_format(data, path.name)
            out_dir.mkdir(parents=True, exist_ok=True)
            target = out_dir / path.name
            target.write_bytes(data)
            rows.append(
                {
                    "member_id": f"{f['file_id']}:0",
                    "file_id": f["file_id"],
                    "parent_member_id": "",
                    "member_index": 0,
                    "member_name": path.name,
                    "member_name_raw": path.name,
                    "name_encoding": "",
                    "extension": path.suffix.lower(),
                    "detected_format": fmt,
                    "size_bytes": len(data),
                    "sha256": f["sha256"],
                    "zip_datetime": "",
                    "local_path": target.relative_to(ROOT).as_posix(),
                }
            )
            continue
        try:
            _walk_zip(data, f["file_id"], out_dir, "", "", rows)
        except zipfile.BadZipFile as exc:
            log.error("Bad zip %s: %s", path, exc)
    MEMBERS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(MEMBERS_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=MEMBER_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows
