"""细胞类型 → 器官。规则见 DECISIONS.md 2026-12-17：只沿本体向上走，绝不向下。

本体用快照内的 uberon.obo（内含 CL 条目），不另取数据源。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ORGANS_JSON = Path(__file__).parents[2] / "web" / "assets" / "organs.json"
MAX_STEPS = 400


@lru_cache(maxsize=4)
def _ontology(obo: Path) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """返回 (名称 → ID，ID → 上位 ID)。上位只取 is_a 与 part_of。"""
    by_name: dict[str, str] = {}
    parents: dict[str, tuple[str, ...]] = {}
    for block in obo.read_text(encoding="utf-8").split("\n\n[Term]\n"):
        found = re.search(r"^id: (\S+)", block, re.M)
        if not found:
            continue
        term = found.group(1)
        if name := re.search(r"^name: (.+)$", block, re.M):
            by_name.setdefault(name.group(1).strip().lower(), term)
        parents[term] = tuple(
            re.findall(r"^is_a: (\S+)", block, re.M)
            + re.findall(r"^relationship: part_of (\S+)", block, re.M)
        )
    return by_name, parents


@lru_cache(maxsize=1)
def _organs() -> frozenset[str]:
    """前端展示的器官，即 L1 解剖图里的那几个。"""
    return frozenset(
        k.replace("_", ":") for k in json.loads(ORGANS_JSON.read_text()) if k.startswith("UBERON_")
    )


def organ_of_cell_type(raw: Path, cell_type: str) -> tuple[str | None, str | None, str | None]:
    """返回 (器官 UBERON ID, 细胞类型 CL ID, 来源库原文)。映射不到则前两项为 None。"""
    first = next((c.strip() for c in (cell_type or "").split(",") if c.strip()), "")
    if not first or first.lower() == "null":
        return None, None, first or None
    by_name, parents = _ontology(raw / "uberon" / "uberon.obo")
    start = by_name.get(first.lower())
    if not start or not start.startswith("CL:"):
        return None, None, first
    organs, seen, queue = _organs(), set(), [start]
    while queue and len(seen) < MAX_STEPS:
        term = queue.pop(0)
        if term in seen:
            continue
        seen.add(term)
        if term in organs:
            return term, start, first
        queue += list(parents.get(term, ()))
    return None, start, first


def organ_above(raw: Path, term_id: str) -> str | None:
    """从一个 CL 或 UBERON 编号沿本体向上找到展示用的器官，找不到返回 None。

    与 organ_of_cell_type 的区别只在入口：那边从名称查编号，这边来源库已经给了编号。
    方向同样只向上，绝不向下（DECISIONS.md 2026-12-17）。
    """
    if not term_id:
        return None
    _by_name, parents = _ontology(raw / "uberon" / "uberon.obo")
    if term_id not in parents:
        return None
    organs, seen, queue = _organs(), set(), [term_id]
    while queue and len(seen) < MAX_STEPS:
        term = queue.pop(0)
        if term in seen:
            continue
        seen.add(term)
        if term in organs:
            return term
        queue += list(parents.get(term, ()))
    return None
