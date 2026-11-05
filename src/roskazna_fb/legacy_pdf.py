"""Разбор исторических PDF-сводок 1997–2004 годов.

Это двухстраничные текстовые PDF «Отчёт об исполнении федерального бюджета на 1 …»
в тыс. руб.: одна сумма кассового исполнения на строку, без кодов классификации.

Строка текста с числом в конце — показатель. Строка без числа — часть наименования:
если следующая строка начинается со строчной буквы, это начало наименования следующего
показателя, иначе — продолжение предыдущего.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

NUM_TAIL = re.compile(r"^(?P<name>.*?)\s*(?P<num>[-–−]?\s?\d+(?:[  ]\d{3})*(?:[.,]\d+)?)\s*$")
NUM_ONLY = re.compile(r"^\d{3}(?:[  ]\d{3})*$")
SKIP = re.compile(r"^(в\s*т\.?\s*ч\.?:?|в том числе:?|из них:?|тыс\.?\s*руб\.?|млн\.?\s*руб\.?)$", re.I)
SECTION_START = [
    (re.compile(r"^доходы", re.I), "income"),
    (re.compile(r"^расходы", re.I), "expense"),
    (re.compile(r"^(дефицит|профицит|превышение)", re.I), "deficit"),
    (re.compile(r"^источники финансирования", re.I), "financing"),
]


@dataclass
class PdfItem:
    order: int
    page: int
    line_no: int
    section: str
    name: str
    value_raw: str
    is_total: bool


def _starts_lower(s: str) -> bool:
    s = s.lstrip("(«\"- ")
    return bool(s) and s[0].islower()


def parse_pdf(path: Path) -> tuple[str, str | None, list[PdfItem]]:
    """Возвращает (заголовок, единица, показатели)."""
    lines: list[tuple[int, int, str]] = []
    with pdfplumber.open(str(path)) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            for lno, line in enumerate(text.splitlines(), start=1):
                line = re.sub(r"\s+", " ", line).strip()
                if line:
                    lines.append((pno, lno, line))
    title_parts: list[str] = []
    unit = None
    items: list[PdfItem] = []
    section = None
    pending: list[str] = []
    started = False
    prev_was_item = False
    for idx, (pno, lno, line) in enumerate(lines):
        low = line.lower()
        um = re.search(r"(тыс|млн|млрд)\.?\s*руб", low)
        if um and not started and unit is None:
            unit = {"тыс": "тыс. руб.", "млн": "млн руб.", "млрд": "млрд руб."}[um.group(1)]
        if re.fullmatch(r"(тыс|млн|млрд)\.?\s*руб\.?", low):
            continue
        if not started:
            if any(p.search(line) for p, _ in SECTION_START) and NUM_TAIL.match(line):
                started = True
            else:
                title_parts.append(line)
                continue
        if SKIP.match(line):
            continue
        if NUM_ONLY.match(line) and items and prev_was_item:
            # перенос числа на следующую строку: «101 129» + «233»
            items[-1].value_raw = f"{items[-1].value_raw} {line}"
            prev_was_item = False
            continue
        m = NUM_TAIL.match(line)
        name_part = m.group("name").strip() if m else ""
        if m and name_part and re.search(r"[А-Яа-яA-Za-z]", name_part):
            full = " ".join(pending + [name_part]).strip()
            pending = []
            for pat, sec in SECTION_START:
                if pat.search(full):
                    section = sec
                    break
            is_total = bool(re.search(r"всего|^дефицит|^профицит", full, re.I))
            items.append(
                PdfItem(len(items) + 1, pno, lno, section or "other", full, m.group("num").replace("\u00a0", " "), is_total)
            )
            prev_was_item = True
            continue
        prev_was_item = False
        # строка без числа — часть наименования
        nxt = lines[idx + 1][2] if idx + 1 < len(lines) else ""
        if _starts_lower(nxt) or not items:
            pending.append(line)
        else:
            items[-1].name = f"{items[-1].name} {line}".strip()
    return " ".join(title_parts), unit, items
