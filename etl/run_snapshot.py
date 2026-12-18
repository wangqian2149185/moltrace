"""MolTrace snapshot 编排：fetch → normalize → merge → precompute。

已实现：fetch（T1）；normalize 的分子解析（T2）、ChEMBL 机制（T3）与 UniProt 蛋白（T4）；
precompute 的器官图（T5）与分子切片（T6），随后比对黄金集（T8）；
normalize 的 PharmGKB 通路（M2 · P4）。merge 仍为空实现。
--dry-run 跑空流程，不下载，仅写一条 snapshot 记录。

约定：
- source_versions 中值为 None 表示"本次未获取"（未查询），不是"无此源"。
  这与 entity.pdb_ids 的 NULL/空数组语义一致：NULL = 未知，不得填近似值。
- 同一 snapshot_id 重跑幂等：记录已存在且源版本一致则不动；不一致则报错，快照不可变。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
sys.path.insert(0, str(REPO_ROOT))  # 允许 python etl/run_snapshot.py 直接运行

from etl.fetch.common import source_version  # noqa: E402
from etl.fetch.sources import FETCHERS, fetch_source  # noqa: E402
from etl.merge.traverse import load_traversal  # noqa: E402
from etl.normalize.aopwiki import load_aopwiki  # noqa: E402
from etl.normalize.compounds import load_compounds  # noqa: E402
from etl.normalize.mechanisms import load_mechanisms  # noqa: E402
from etl.normalize.pathways import load_pathways  # noqa: E402
from etl.normalize.protein_organs import load_protein_organs  # noqa: E402
from etl.normalize.proteins import load_proteins  # noqa: E402
from etl.normalize.reactome import load_reactome  # noqa: E402
from precompute.golden import compare  # noqa: E402
from precompute.organs import write_organs  # noqa: E402
from precompute.pathways import write_pathways  # noqa: E402
from precompute.slices import write_slices  # noqa: E402

# M1 需要的源（见 M1_TASKS.md T1）。新增源前必须更新 DATA_SOURCES.md 并记入 DECISIONS.md。
M1_SOURCES: tuple[str, ...] = tuple(FETCHERS)

STAGES: tuple[str, ...] = ("fetch", "normalize", "merge", "precompute")


@dataclass
class RunContext:
    snapshot_id: str
    dry_run: bool
    raw_dir: Path
    slices_dir: Path
    dsn: str = ""
    # None = 未获取。fetch 阶段填入 {"version":..., "sha256":..., "fetched_at":...}
    source_versions: dict[str, dict | None] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    golden_changes: dict[str, str] = field(default_factory=dict)


def stage_fetch(ctx: RunContext) -> None:
    ctx.source_versions = {s: None for s in M1_SOURCES}
    if ctx.dry_run:
        ctx.log.append("fetch: skipped (dry-run)")
        return
    for name in M1_SOURCES:
        print(f"fetch {name} ...", flush=True)
        manifest, fresh = fetch_source(name, ctx.raw_dir)
        ctx.source_versions[name] = source_version(manifest)
        state = "downloaded" if fresh else "already present, checksums verified"
        print(f"fetch {name}: {state}, version {manifest['version']}", flush=True)


def stage_normalize(ctx: RunContext) -> None:
    if ctx.dry_run:
        ctx.log.append("normalize: skipped (dry-run)")
        return
    import psycopg

    loaders = (
        ("compounds", load_compounds),
        ("proteins", load_proteins),
        ("protein_organs", load_protein_organs),
        ("mechanisms", load_mechanisms),  # 依赖前两步
        ("pathways", load_pathways),  # 依赖 compounds 与 proteins
        ("reactome", load_reactome),  # 同上
        ("aopwiki", load_aopwiki),  # 依赖 compounds
        # B 级遍历放在最后：它只用库里已有的 A 级记录
        ("traversal", load_traversal),
    )
    for name, load in loaders:
        with psycopg.connect(ctx.dsn) as conn:
            stats = load(conn, ctx.snapshot_id, ctx.raw_dir)
        ctx.log.append(f"normalize {name}: {stats}")


def stage_merge(ctx: RunContext) -> None:
    ctx.log.append("merge: no adapters yet")


def stage_precompute(ctx: RunContext) -> None:
    if ctx.dry_run:
        ctx.log.append("precompute: skipped (dry-run)")
        return
    import psycopg

    ctx.log.append(f"precompute: {write_organs(ctx.raw_dir)} organ outlines")
    with psycopg.connect(ctx.dsn) as conn:
        # 多条查询须看到同一时刻的数据
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        ctx.log.append(f"precompute: {write_pathways(conn, ctx.snapshot_id)} top-level pathways")
        count = write_slices(conn, ctx.snapshot_id, ctx.slices_dir)
        ctx.golden_changes = compare(conn, ctx.snapshot_id, ctx.slices_dir.parent)
    ctx.log.append(f"precompute: {count} slices")


STAGE_FUNCS = {
    "fetch": stage_fetch,
    "normalize": stage_normalize,
    "merge": stage_merge,
    "precompute": stage_precompute,
}


def write_snapshot_record(ctx: RunContext, dsn: str) -> bool:
    """写入 snapshot 记录。返回 True 表示新插入，False 表示已存在（幂等跳过）。"""
    import psycopg

    notes = "dry-run: empty pipeline" if ctx.dry_run else None
    with psycopg.connect(dsn) as conn:
        cur = conn.execute(
            """
            INSERT INTO snapshot (id, source_versions, notes)
            VALUES (%s, %s::jsonb, %s)
            ON CONFLICT (id) DO NOTHING
            """,
            (ctx.snapshot_id, json.dumps(ctx.source_versions, sort_keys=True), notes),
        )
        if cur.rowcount == 1:
            return True
        stored = conn.execute(
            "SELECT source_versions FROM snapshot WHERE id = %s", (ctx.snapshot_id,)
        ).fetchone()[0]
        if stored != ctx.source_versions:
            raise RuntimeError(
                f"snapshot '{ctx.snapshot_id}' already exists with different source versions"
            )
        return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="MolTrace snapshot ETL")
    p.add_argument(
        "--snapshot-id", help="快照 ID，如 2026-12-chembl37-uniprot2026_05；dry-run 默认 'dry-run'"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="跑空流程，不下载、不转换，仅写 snapshot 记录"
    )
    p.add_argument("--fetch-only", action="store_true", help="只执行 fetch 阶段（T1）")
    p.add_argument("--dsn", default=os.environ.get("MOLTRACE_DSN", "dbname=moltrace"))
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    snapshot_id = args.snapshot_id or ("dry-run" if args.dry_run else None)
    if not snapshot_id:
        print("error: --snapshot-id is required unless --dry-run", file=sys.stderr)
        return 2

    ctx = RunContext(
        snapshot_id=snapshot_id,
        dry_run=args.dry_run,
        raw_dir=DATA_DIR / "raw" / snapshot_id,
        slices_dir=DATA_DIR / "slices" / snapshot_id,
        dsn=args.dsn,
    )
    # snapshot 记录是后续各阶段所有表的外键目标，fetch 完成后立即写入
    stage_fetch(ctx)
    inserted = write_snapshot_record(ctx, args.dsn)
    for name in () if args.fetch_only else STAGES[1:]:
        STAGE_FUNCS[name](ctx)

    for line in ctx.log:
        print(line)
    print(
        f"snapshot '{ctx.snapshot_id}': {'inserted' if inserted else 'already exists (unchanged)'}"
    )
    if ctx.golden_changes:
        print(
            f"黄金集有变化：{'、'.join(ctx.golden_changes)}。"
            f"用 python -m precompute.golden --snapshot-id {ctx.snapshot_id} 查看，"
            "人工确认后加 --accept 更新存档",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
