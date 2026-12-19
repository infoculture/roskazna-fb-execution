"""Тип строки (row_kind) и признак листовой строки (is_leaf).

Печатные формы перечисляют строки в порядке обхода дерева «сверху вниз»: итог,
затем раздел, затем его детализация и т. д. Поэтому строка — лист, если следующая
за ней строка того же листа не является её потомком.

«Потомок» определяется по кодам:

* доходы и источники — по маске КБК: потомок совпадает с родителем во всех
  ненулевых позициях кода (``10100000000000000`` → ``10101000000000110``);
* расходы — покомпонентно (глава, Рз/Пр, ЦСР, ВР): пустой компонент родителя
  допускает любой компонент потомка, а заполненный должен совпадать по маске;
* строка-итог (маркер x/х или нет кодов) — родитель всех строк с кодами;
* строки без кодов в формах без кодов (баланс, оперативный отчёт) — листы.

Это эвристика для навигации и контроля. Для агрегирования используйте явный
уровень (``row_kind``) и документированные правила (docs/database.md).
"""

from __future__ import annotations

import re

EXPENSE_KEYS = ("admin_code", "section_code", "target_code", "expense_type_code", "kosgu_code")


def _mask_extends(parent: str, child: str) -> bool:
    """child совпадает с parent во всех позициях, где у parent не '0'."""
    if len(parent) != len(child):
        return False
    return all(p == "0" or p == c for p, c in zip(parent, child))


# ЦСР агрегирующей строки национального проекта: буква федерального проекта повторена
# в 6-й позиции, далее нули («221G3G0000», «291GАG0000»); такие строки печатаются с 2019 г.
NATPROJECT_AGG = re.compile(r"^...(?P<l>[^0-9]).(?P=l)0000$")


def _prefix_extends(parent: str, child: str, key: str, flat_vr: bool = False) -> bool:
    """Покомпонентное правило для расходов.

    * Рз/Пр: раздел «XX00» — родитель подразделов «XXYY»;
    * ЦСР, ВР, КОСГУ: родитель — код с хвостовыми нулями, потомок начинается с его
      значащей части (``1540990000`` → ``1540990038``; ``100`` → ``121``; ``210`` → ``211``).
      Нули внутри кода значимы: ``4732092002`` не родитель ``4732092062``.
    """
    if len(parent) != len(child) or parent == child:
        return False
    if key == "section_code":
        return parent.endswith("00") and child[:2] == parent[:2]
    if key == "expense_type_code" and flat_vr:
        return False  # КВР в отчётах до 01.01.2012 — плоский перечень (120 и 125 — соседи)
    if key == "target_code" and NATPROJECT_AGG.match(parent):
        # агрегирующая строка нацпроекта «221G3G0000» → детали «221G308100»
        return child.startswith(parent[:5]) and child != parent
    stem = parent.rstrip("0")
    return bool(stem) and len(stem) < len(parent) and child.startswith(stem)


# Сегменты 17-значного кода без главы: (группа, подгруппа, статья, подстатья, элемент, подвид, аналитика).
# Доходы:   1 + 2 + 2 + 3 + 2 + 4 + 3   («1 01 02 010 01 1000 110»)
# Источники: 2 + 2 + 2 + 2 + 2 + 4 + 3  («01 05 02 01 01 0000 510»)
SEGMENTS = {
    "income": ((0, 1), (1, 3), (3, 5), (5, 8), (8, 10), (10, 14), (14, 17)),
    "financing": ((0, 2), (2, 4), (4, 6), (6, 8), (8, 10), (10, 14), (14, 17)),
}


def _seg(tail: str, section: str, i: int) -> str:
    a, b = SEGMENTS.get(section, SEGMENTS["income"])[i]
    return tail[a:b]


def kbk_level(tail: str | None, section: str = "income") -> str | None:
    """Уровень 17-значного кода дохода/источника (без главы).

    Элемент (уровень бюджета, «01» — федеральный) заполнен уже на уровне статьи,
    поэтому уровень определяется по самому детальному ненулевому сегменту без учёта
    элемента и аналитики.
    """
    if not tail or len(tail) != 17 or not tail[:13].isdigit():
        return None
    if set(_seg(tail, section, 5)) != {"0"}:
        return "kbk_subtype"
    if set(_seg(tail, section, 3)) != {"0"}:
        return "kbk_subarticle"
    if set(_seg(tail, section, 2)) != {"0"}:
        return "kbk_article"
    if set(_seg(tail, section, 1)) != {"0"}:
        return "kbk_subgroup"
    return "kbk_group"


def expense_level(codes: dict, flat_vr: bool = False) -> str | None:
    vr = codes.get("expense_type_code")
    if vr and flat_vr:
        return "expense_type"
    if vr:
        return "expense_type_group" if vr.endswith("00") or (len(vr) == 3 and vr[1:] == "00") else "expense_type"
    if codes.get("target_code"):
        return "target"
    sec = codes.get("section_code")
    if sec:
        return "section" if sec.endswith("00") else "subsection"
    if codes.get("kosgu_code"):
        return "kosgu"
    if codes.get("admin_code"):
        return "admin"
    return None


TOTAL_NAME = re.compile(r"^\s*(итого|всего|баланс\b)|\s-?\s*всего\s*(в том числе:?)?\s*$|,\s*всего\b", re.I)


def row_kind(section: str, codes: dict, is_total_marker: bool, has_values: bool, name: str | None = None,
             flat_vr: bool = False, line_code: str | None = None) -> str:
    if not name and not codes and not is_total_marker and not line_code and has_values:
        # числа без наименования и кодов: контрольные суммы под таблицей, «хвосты» печати
        return "unnamed"
    if is_total_marker and set(codes) == {"admin_code"}:
        return "admin"  # строка главы с маркером x в остальных кодовых колонках
    if is_total_marker:
        return "total"
    if name and TOTAL_NAME.search(name) and not codes:
        return "total"
    if section in ("income", "financing"):
        tail = codes.get("classification_tail") or (codes.get("classification_code") or "")[-17:] or None
        lvl = kbk_level(tail, section)
        if lvl:
            return lvl
        if codes.get("admin_code"):
            return "admin"
        if codes.get("kosgu_code"):
            return "kosgu"
        return "total" if has_values else "heading"
    if section == "expense":
        lvl = expense_level(codes, flat_vr)
        if lvl:
            return lvl
        return "total" if has_values else "heading"
    if codes:
        return "line"
    return "line" if has_values else "heading"


def mark_natproject_groups(rows: list[dict]) -> None:
    """Группы ВР агрегирующих строк нацпроектов → ``expense_type_group_np``.

    С 2019 г. ведомственная структура печатает федеральный проект дважды: агрегирующую
    ЦСР («082R3R0000») с группами ВР и затем направления («082R310800») с теми же группами
    ВР. План задан там, где он есть (обычно на агрегирующей строке), а исполнение у
    агрегирующей строки повторяет сумму направлений (иногда пусто). Поэтому строка группы ВР
    агрегирующей ЦСР, под которой есть группа ВР направления того же проекта (та же глава,
    Рз/Пр и группа ВР), помечается отдельно: план суммируется по ``row_kind LIKE
    'expense_type_group%'``, исполнение — только по ``expense_type_group``.
    """
    def key(c: dict) -> tuple:
        return c.get("admin_code"), c.get("section_code"), c["target_code"][:5], c.get("expense_type_code")

    groups = [r for r in rows if r.get("row_kind") == "expense_type_group" and len(r["codes"].get("target_code") or "") == 10]
    details = {key(r["codes"]) for r in groups if not NATPROJECT_AGG.match(r["codes"]["target_code"])}
    for r in groups:
        if NATPROJECT_AGG.match(r["codes"]["target_code"]) and key(r["codes"]) in details:
            r["row_kind"] = "expense_type_group_np"


def _expense_desc(parent: dict, child: dict, flat_vr: bool = False) -> bool:
    if all(not parent.get(k) for k in EXPENSE_KEYS):
        return False
    strictly = False
    for k in EXPENSE_KEYS:
        p, c = parent.get(k), child.get(k)
        if not p:
            if c:
                strictly = True
            continue
        if not c:
            return False
        if p == c:
            continue
        if k == "admin_code" or not _prefix_extends(p, c, k, flat_vr):
            return False
        strictly = True
    return strictly


def _kbk_desc(parent: dict, child: dict, section: str = "income") -> bool:
    pa, ca = parent.get("admin_code"), child.get("admin_code")
    pt = parent.get("classification_tail") or (parent.get("classification_code") or "")[-17:] or None
    ct = child.get("classification_tail") or (child.get("classification_code") or "")[-17:] or None
    if pa and pa != "000" and ca != pa:
        return False
    if not pt:
        # строка главного администратора — родитель кодов этой главы
        return bool(pa and ca == pa and ct)
    if not ct or pt == ct or len(pt) != 17 or len(ct) != 17:
        return False
    # Строка с ненулевым подвидом (позиции 11–14) — самостоятельная детальная строка.
    # Подвиды не вкладываются друг в друга: у «Утилизационного сбора» строка 1000 —
    # основная сумма, а 1010/1020 — пени и проценты, а не её слагаемые.
    if pt[10:14] != "0000":
        return False
    # Аналитика (последние 3 знака) иерархична по префиксу: 000 → 700 → 710, 500 → 510.
    stem = pt[14:].rstrip("0")
    return _mask_extends(pt[:14], ct[:14]) and ct[14:].startswith(stem)


def _tail(codes: dict) -> str | None:
    return codes.get("classification_tail") or (codes.get("classification_code") or "")[-17:] or None


def compute_leaves(section: str, rows: list[dict], flat_vr: bool = False) -> list[bool]:
    """rows — список словарей с ключами codes, row_kind; порядок как в листе.

    Доходы и источники: строки с разной аналитикой (КОСГУ 410/440) печатаются
    вперемешку, и потомок может идти не сразу за родителем. Поэтому для строк ниже
    поэтому потомок ищется во всём поддереве кода: среди следующих строк той же главы,
    первые 14 знаков которых продолжают код строки по маске.
    """
    n = len(rows)
    flags = []
    for i, r in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < n else None
        if r["row_kind"] in ("total", "heading", "unnamed"):
            flags.append(nxt is None and r["row_kind"] != "unnamed")
            continue
        if nxt is None:
            flags.append(True)
            continue
        if section in ("income", "financing"):
            t = _tail(r["codes"])
            if not t or len(t) != 17:
                flags.append(not _kbk_desc(r["codes"], nxt["codes"], section))
                continue
            if t[10:14] != "0000":
                flags.append(True)  # строка подвида — всегда детальная
                continue
            # Просматриваем поддерево кода: строки той же главы, чьи первые 14 знаков
            # продолжают код по маске (включая «соседей» с другой аналитикой 410/440).
            base, admin = t[:14], r["codes"].get("admin_code")
            parent = False
            for j in range(i + 1, n):
                cj = rows[j]["codes"]
                tj = _tail(cj)
                if not tj or len(tj) != 17 or cj.get("admin_code") != admin or not _mask_extends(base, tj[:14]):
                    break
                if _kbk_desc(r["codes"], cj, section):
                    parent = True
                    break
            flags.append(not parent)
        elif section == "expense":
            flags.append(not _expense_desc(r["codes"], nxt["codes"], flat_vr))
        else:
            flags.append(True)
    return flags
