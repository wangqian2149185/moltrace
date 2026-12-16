#!/usr/bin/env python3
"""MolTrace 规则检查 —— 把 CLAUDE.md 的硬约束变成可执行的 CI 检查。

查三件事：
  R5  许可白名单：代码里不得出现被排除数据源的网络端点
  R3  证据下限：A/B/C 级的边必须至少有 1 条引用
  R4  provenance 必填：节点与边必须带来源与快照版本
另有一项不阻断的提醒：UI 文案里的推断性措辞（CLAUDE.md §6）

用法：python3 tools/check_policy.py [仓库根目录]
退出码：0 通过，1 有阻断性问题
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# 只扫代码与产物目录。文档里本来就要讨论这些源，扫文档会全是误报。
CODE_DIRS = ("etl", "resolver", "precompute", "web", "tools", "db", "tests")
CODE_SUFFIXES = {".py", ".js", ".ts", ".html", ".sql", ".sh", ".yml", ".yaml", ".toml"}

# 按主机名匹配，不按产品名 —— DrugBank ID 作为 xref 存储是允许的（CLAUDE.md §3），
# 真正要拦的是去这些站点取数的行为。
FORBIDDEN_ENDPOINTS = {
    r"kegg\.jp": "KEGG（API/批量使用受授权限制）",
    r"genome\.jp/kegg": "KEGG（API/批量使用受授权限制）",
    r"drugbank\.com": "DrugBank（CC BY-NC，且学术下载暂停）",
    r"drugbank\.ca": "DrugBank（CC BY-NC，且学术下载暂停）",
    r"reactome\.org/download.*fi|FIsInGene": "Reactome FI Network（含授权 KEGG 注释，不可再分发）",
}

# 不阻断，只提醒：用户可见文案不应出现推断性措辞
HEDGE_WORDS = ["可能是", "推测", "预计", "大概率", "疑似", "likely to be", "probably"]

errors: list[str] = []
warnings: list[str] = []


def iter_code_files(root: Path):
    for d in CODE_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in CODE_SUFFIXES:
                yield p


def check_licenses(root: Path) -> None:
    """R5：被排除的数据源不得出现在代码里。"""
    for path in iter_code_files(root):
        if path.name == "check_policy.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern, why in FORBIDDEN_ENDPOINTS.items():
            for m in re.finditer(pattern, text, re.IGNORECASE):
                line = text[: m.start()].count("\n") + 1
                errors.append(
                    f"[R5 许可] {path.relative_to(root)}:{line} 命中被排除的数据源 —— {why}"
                )


def check_slices(root: Path) -> None:
    """R3 + R4：对已生成的切片做证据与 provenance 检查。"""
    slice_dir = root / "data" / "slices"
    if not slice_dir.is_dir():
        print("· 尚无 data/slices/，跳过 R3/R4 检查（ETL 跑过之后才有意义）")
        return

    files = sorted(slice_dir.rglob("*.json"))
    if not files:
        print("· data/slices/ 为空，跳过 R3/R4 检查")
        return

    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"[切片] {path.relative_to(root)} 不是合法 JSON：{exc}")
            continue

        rel = path.relative_to(root)
        if not data.get("snapshot_version"):
            errors.append(f"[R4 provenance] {rel} 缺少 snapshot_version")

        for kind in ("nodes", "edges"):
            for i, item in enumerate(data.get(kind, [])):
                ident = item.get("id") or f"{kind}[{i}]"
                tier = item.get("tier")

                if not item.get("source_db"):
                    errors.append(f"[R4 provenance] {rel} {ident} 缺少 source_db")
                if not item.get("source_record_id") and tier != "D":
                    errors.append(f"[R4 provenance] {rel} {ident} 缺少 source_record_id")
                if tier not in {"A", "B", "C", "D"}:
                    errors.append(f"[R4 provenance] {rel} {ident} 的 tier 非法：{tier!r}")

                if kind == "edges" and tier in {"A", "B", "C"} and not item.get("refs"):
                    errors.append(
                        f"[R3 证据] {rel} {ident} 是 {tier} 级但没有任何引用。"
                        " 规则要求至少 1 条 PMID/DOI/专利/监管文件，否则只能标 D 级"
                    )

                if (
                    kind == "edges"
                    and tier == "B"
                    and (item.get("hop_count") is None or not item.get("traversal_path"))
                ):
                    errors.append(
                        f"[B 级可回溯] {rel} {ident} 是遍历得出的，"
                        " 必须带 hop_count 与 traversal_path"
                    )


def check_wording(root: Path) -> None:
    """CLAUDE.md §6：UI 文案不应出现推断性措辞。只提醒，不阻断。"""
    web = root / "web"
    if not web.is_dir():
        return
    for path in web.rglob("*"):
        if not path.is_file() or path.suffix not in {".html", ".js", ".ts"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for word in HEDGE_WORDS:
            for m in re.finditer(re.escape(word), text):
                line = text[: m.start()].count("\n") + 1
                warnings.append(
                    f"[措辞] {path.relative_to(root)}:{line} 出现「{word}」。"
                    " 确认这不是展示给用户的推断性表述"
                )


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    print(f"MolTrace 规则检查 @ {root}\n")

    check_licenses(root)
    check_slices(root)
    check_wording(root)

    for w in warnings:
        print(f"⚠  {w}")
    if warnings:
        print()

    if errors:
        for e in errors:
            print(f"✗  {e}")
        print(f"\n{len(errors)} 项违反规则。详见 CLAUDE.md §1。")
        return 1

    print("✓ 规则检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
