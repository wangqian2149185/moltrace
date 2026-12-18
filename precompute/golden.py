"""T8：黄金测试集回归与覆盖率报告。

python -m precompute.golden --snapshot-id ID             与 tests/golden/ 比对，有变化则退出码 1
python -m precompute.golden --snapshot-id ID --accept    人工确认变化后，更新存档
python -m precompute.golden --snapshot-id ID --report F  另写覆盖率报告

存档不含快照版本号，所以换快照后只显示内容上的变化。
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
from pathlib import Path

import psycopg

from web.server import SLICES, lookup

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "tests" / "golden"
# 最后一个是 ChEMBL 收录、但没有名称也没有作用机制记录的化合物
GOLDEN = {
    "acetaminophen": "对乙酰氨基酚",
    "warfarin": "华法林",
    "tacrolimus": "他克莫司",
    "metformin": "二甲双胍",
    "cisplatin": "顺铂",
    "clopidogrel": "氯吡格雷",
    "colchicine": "秋水仙碱",
    "no_record": "CHEMBL6329",
}


def render(conn, sid: str, query: str, slices: Path = SLICES) -> str:
    got = lookup(conn, sid, query, slices)
    body = None
    if got["has_slice"]:
        path = slices / sid / f"{got['resolution']['data_inchikey']}.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        del body["snapshot_version"]
    return json.dumps({**got, "slice": body}, ensure_ascii=False, indent=1) + "\n"


def compare(conn, sid: str, slices: Path = SLICES, golden: Path = GOLDEN_DIR) -> dict[str, str]:
    """返回 {名称: 差异}，只含有变化的分子；没有存档也算变化。"""
    out = {}
    for name, query in GOLDEN.items():
        path = golden / f"{name}.json"
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        new = render(conn, sid, query, slices)
        if old != new:
            out[name] = "\n".join(
                difflib.unified_diff(
                    old.splitlines(), new.splitlines(), "存档", "本次", lineterm="", n=1
                )
            )
    return out


def accept(conn, sid: str, slices: Path = SLICES, golden: Path = GOLDEN_DIR) -> None:
    golden.mkdir(parents=True, exist_ok=True)
    for name, query in GOLDEN.items():
        (golden / f"{name}.json").write_text(render(conn, sid, query, slices), encoding="utf-8")


def coverage(conn, sid: str) -> dict[str, float | int]:
    def one(sql: str):
        return conn.execute(sql, {"s": sid}).fetchone()

    edge_refs = """WITH r AS (
        SELECT e.id, count(v.*) FILTER (WHERE v.kind <> 'db_record') AS lit,
               count(v.*) FILTER (WHERE v.kind = 'pmid') AS pmid
        FROM edge e LEFT JOIN evidence v ON v.edge_id = e.id
        WHERE e.snapshot_id = %(s)s AND e.tier = 'A' GROUP BY e.id)
        SELECT count(*), coalesce(avg(lit), 0)::float8, coalesce(avg(pmid), 0)::float8,
               count(*) FILTER (WHERE lit = 0), count(*) FILTER (WHERE lit >= 3) FROM r"""
    edges, lit, pmid, no_lit, three = one(edge_refs)
    used = """FROM entity p WHERE p.snapshot_id = %(s)s AND p.type = 'protein'
              AND EXISTS (SELECT 1 FROM edge e WHERE e.target_entity = p.id)"""
    proteins, no_pdb, not_queried = one(
        f"""SELECT count(*), count(*) FILTER (WHERE p.pdb_ids = '{{}}'),
                   count(*) FILTER (WHERE p.pdb_ids IS NULL) {used}"""
    )
    reactions, with_organ, pathways, rx_pmids = one(
        """SELECT count(*), count(*) FILTER (WHERE r.organ_uberon IS NOT NULL),
                  count(DISTINCT r.pathway_id),
                  coalesce(avg((SELECT count(*) FROM reaction_evidence v
                                WHERE v.reaction_id = r.id AND v.kind = 'pmid')), 0)::float8
           FROM reaction r WHERE r.snapshot_id = %(s)s"""
    )
    aops, events, relations, with_organ_ev = one(
        """SELECT (SELECT count(*) FROM tox_aop WHERE snapshot_id = %(s)s),
                  (SELECT count(*) FROM tox_event WHERE snapshot_id = %(s)s),
                  (SELECT count(*) FROM tox_relation WHERE snapshot_id = %(s)s),
                  (SELECT count(*) FROM tox_event
                   WHERE snapshot_id = %(s)s AND display_organ IS NOT NULL)"""
    )
    tox_lit = one(
        """SELECT count(*) FILTER (WHERE NOT lit), count(*) FROM (
             SELECT r.id, EXISTS (SELECT 1 FROM tox_evidence v
               WHERE v.object_kind = 'relation' AND v.object_id = r.id
                 AND v.kind <> 'db_record') AS lit
             FROM tox_relation r WHERE r.snapshot_id = %(s)s) x"""
    )
    return {
        "molecules": one("SELECT count(*) FROM compound WHERE snapshot_id = %(s)s")[0],
        "aops": aops,
        "tox_events": events,
        "tox_relations": relations,
        "tox_events_with_organ": with_organ_ev,
        "tox_relations_without_literature": tox_lit[0],
        "molecules_with_a_cascade": one(
            """SELECT count(DISTINCT s.entity_id) FROM tox_aop_stressor s
               JOIN tox_aop a ON a.id = s.aop_id WHERE a.snapshot_id = %(s)s"""
        )[0],
        "tox_gaps": one("SELECT count(*) FROM tox_gap WHERE snapshot_id = %(s)s")[0],
        "b_edges": one("SELECT count(*) FROM edge WHERE snapshot_id = %(s)s AND tier = 'B'")[0],
        "b_edges_one_hop": one(
            "SELECT count(*) FROM edge WHERE snapshot_id = %(s)s AND tier = 'B' AND hop_count = 1"
        )[0],
        "molecules_with_b_edges": one(
            """SELECT count(DISTINCT e.source_entity) FROM edge e
               WHERE e.snapshot_id = %(s)s AND e.tier = 'B'"""
        )[0],
        "reactions": reactions,
        "reaction_pathways": pathways,
        "reactions_with_organ": with_organ,
        "pmids_per_reaction": rx_pmids,
        "reaction_gaps": one("SELECT count(*) FROM reaction_gap WHERE snapshot_id = %(s)s")[0],
        "molecules_in_reactions": one(
            """SELECT count(DISTINCT e.primary_id) FROM reaction_participant p
               JOIN entity e ON e.id = p.entity_id AND e.type = 'compound'
               JOIN reaction r ON r.id = p.reaction_id AND r.source_db = p.source_db
               WHERE r.snapshot_id = %(s)s AND p.role IN ('substrate','product')"""
        )[0],
        "molecules_with_a_edges": one(
            "SELECT count(*) FROM coverage WHERE snapshot_id = %(s)s AND tier_a_edges > 0"
        )[0],
        "molecules_with_gaps_only": one(
            """SELECT count(DISTINCT g.inchikey) FROM mechanism_gap g
               WHERE g.snapshot_id = %(s)s AND NOT EXISTS (
                 SELECT 1 FROM coverage c WHERE c.snapshot_id = g.snapshot_id
                 AND c.primary_id = g.inchikey AND c.tier_a_edges > 0)"""
        )[0],
        "a_edges": edges,
        "refs_per_edge": lit,
        "pmids_per_edge": pmid,
        "a_edges_without_literature": no_lit,
        "a_edges_with_three_refs": three,
        "target_proteins": proteins,
        "proteins_without_structure": no_pdb,
        "proteins_structure_not_queried": not_queried,
        "proteins_with_organs": one(
            f"""SELECT count(*) {used}
                AND EXISTS (SELECT 1 FROM protein_organ o WHERE o.entity_id = p.id)"""
        )[0],
        "proteins_without_direct_location": one(
            f"""SELECT count(*) {used} AND NOT EXISTS (SELECT 1 FROM protein_location l
                WHERE l.entity_id = p.id AND l.basis = 'direct' AND l.name IS NOT NULL)"""
        )[0],
    }


def report(sid: str, c: dict) -> str:
    def share(part: str, whole: str) -> str:
        return f"{c[part]:,}（{c[part] / c[whole]:.1%}）" if c[whole] else f"{c[part]:,}"

    return f"""# 覆盖率报告

快照：`{sid}`。由 `python -m precompute.golden` 生成，请勿手改。

| 分子 | 数量 |
|---|---|
| 收录的分子 | {c["molecules"]:,} |
| 能产出 A 级作用关系 | {c["molecules_with_a_edges"]:,} |
| 有机制记录但画不成关系，附原因 | {c["molecules_with_gaps_only"]:,} |
| 出现在某一步反应里 | {c["molecules_in_reactions"]:,} |

| 反应（代谢、转运） | 数量 |
|---|---|
| 入库的反应 | {c["reactions"]:,} |
| 来自策展通路 | {c["reaction_pathways"]:,} 条 |
| 带器官 | {share("reactions_with_organ", "reactions")} |
| 平均每步的 PMID | {c["pmids_per_reaction"]:.2f} |
| 来源库有、但画不出来并记下原因 | {c["reaction_gaps"]:,} |

| A 级作用关系 | 数量 |
|---|---|
| 总数 | {c["a_edges"]:,} |
| 平均每条的文献或监管文件 | {c["refs_per_edge"]:.2f} |
| 平均每条的 PMID | {c["pmids_per_edge"]:.2f} |
| 有 3 条以上文献 | {share("a_edges_with_three_refs", "a_edges")} |
| 只有来源记录编号，无文献引用 | {share("a_edges_without_literature", "a_edges")} |

| 靶点蛋白 | 数量 |
|---|---|
| 总数 | {c["target_proteins"]:,} |
| 无结构数据 | {share("proteins_without_structure", "target_proteins")} |
| 结构未查询 | {share("proteins_structure_not_queried", "target_proteins")} |
| 没有直接证据的亚细胞定位 | {share("proteins_without_direct_location", "target_proteins")} |
| 有器官数据 | {share("proteins_with_organs", "target_proteins")} |

| B 级确定性遍历 | 数量 |
|---|---|
| 走出来的作用关系 | {c["b_edges"]:,} |
| 其中一步可达 | {share("b_edges_one_hop", "b_edges")} |
| 有 B 级关系的分子 | {c["molecules_with_b_edges"]:,} |

| 毒理级联 | 数量 |
|---|---|
| 入库的 AOP | {c["aops"]:,} |
| 事件 | {c["tox_events"]:,} |
| 事件关系 | {c["tox_relations"]:,} |
| 事件能落到解剖图器官上 | {share("tox_events_with_organ", "tox_events")} |
| 关系只有策展记录编号，无文献引用 | {share("tox_relations_without_literature", "tox_relations")} |
| 被列为某条 AOP 应激源的分子 | {c["molecules_with_a_cascade"]:,} |
| 来源库有、但画不出来并记下原因 | {c["tox_gaps"]:,} |

机制数据来自 ChEMBL（CC BY-SA 3.0），通路数据来自 PharmGKB / ClinPGx（CC BY-SA 4.0，且不得出售），
Reactome（CC0），毒理级联来自 AOP-Wiki（逐条 AOP 授权，只收 BY-SA 与 Open for adoption），
蛋白数据来自 UniProt（CC BY 4.0）。
"""


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m precompute.golden")
    p.add_argument("--snapshot-id", required=True)
    p.add_argument("--dsn", default=os.environ.get("MOLTRACE_DSN", "dbname=moltrace"))
    p.add_argument("--accept", action="store_true", help="人工确认变化后更新存档")
    p.add_argument("--report", type=Path, help="覆盖率报告的输出路径")
    args = p.parse_args()
    with psycopg.connect(args.dsn) as conn:
        conn.read_only = True
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            text = report(args.snapshot_id, coverage(conn, args.snapshot_id))
            args.report.write_text(text, encoding="utf-8")
        if args.accept:
            accept(conn, args.snapshot_id)
            return 0
        changed = compare(conn, args.snapshot_id)
    for name, diff in changed.items():
        print(f"== {name}\n{diff}")
    print(f"黄金集：{len(GOLDEN) - len(changed)} 个不变，{len(changed)} 个有变化")
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
