"""T6：每个有 A 级边的分子生成一份 data/slices/<snapshot_id>/<inchikey>.json。

结构沿用原型的 DB 常量（molecule / organs / nodes / edges / gaps），差别：
- 蛋白的器官是列表，来自 C 级人工小表；作用关系不按器官拆分
- 定位逐条带 basis（依据），不压成一个字符串
- 边的 sources[] 保留原始靶点，同一 target_id 的边在界面上归组
- 坐标不在切片里，由前端布局
"""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from pathlib import Path

from psycopg.rows import dict_row

SCHEMA_VERSION = 1
CLASS_KEY = {
    "metabolism": "met",
    "pharmacodynamics": "pd",
    "toxicology": "tox",
    "transport": "transport",
    "other": "other",
}
# 本快照没有接入这些内容的来源。是"未接入"，不是"查过但没有记录"（R2）
NOT_INTEGRATED = ("metabolism", "toxicology", "transport")
LICENSES = {
    "chembl": {"license": "CC BY-SA 3.0", "share_alike": True},
    "uniprot": {"license": "CC BY 4.0", "share_alike": False},
    "wikidata": {"license": "CC0", "share_alike": False},
}


def _group(conn, sql: str, snapshot_id: str) -> dict:
    """首列 k 为分组键，其余列为内容。"""
    out = defaultdict(list)
    for row in conn.cursor(row_factory=dict_row).execute(sql, (snapshot_id,)):
        out[row.pop("k")].append(row)
    return out


def _load(conn, sid: str) -> dict:
    cur = conn.cursor(row_factory=dict_row)
    edges = cur.execute(
        """SELECT e.id, c.primary_id AS inchikey, p.primary_id AS target, e.interaction,
                  e.class::text AS class, e.tier::text AS tier, e.conflict_flag
           FROM edge e JOIN entity c ON c.id = e.source_entity AND c.type = 'compound'
           JOIN entity p ON p.id = e.target_entity
           WHERE e.snapshot_id = %s
           ORDER BY c.primary_id, p.primary_id, e.interaction""",
        (sid,),
    ).fetchall()
    return {
        "edges": edges,
        "compounds": {
            r["inchikey"]: r
            for r in cur.execute(
                """SELECT e.primary_id AS inchikey, e.name_en, e.source_db, e.source_record_id,
                          e.tier::text AS tier, c.pubchem_cids, c.inchikey_source, c.id
                   FROM entity e JOIN compound c
                     ON c.snapshot_id = e.snapshot_id AND c.inchikey = e.primary_id
                   WHERE e.snapshot_id = %s AND e.type = 'compound'""",
                (sid,),
            )
        },
        "proteins": {
            r["accession"]: r
            for r in cur.execute(
                """SELECT DISTINCT p.primary_id AS accession, p.name_en, p.xrefs, p.pdb_ids,
                          p.source_db, p.source_record_id, p.tier::text AS tier
                   FROM entity p JOIN edge e ON e.target_entity = p.id
                   WHERE e.snapshot_id = %s AND p.type = 'protein'""",
                (sid,),
            )
        },
        "sources": _group(
            conn,
            """SELECT s.edge_id AS k, s.source_db, s.source_record_id, s.share_alike,
                      s.target_id, s.target_name, s.target_type, s.target_members,
                      s.molecule_record_id, s.description, s.comment, s.variant,
                      s.direct_interaction
               FROM edge_source s JOIN edge e ON e.id = s.edge_id WHERE e.snapshot_id = %s
               ORDER BY s.edge_id, s.source_db, s.source_record_id""",
            sid,
        ),
        "refs": _group(
            conn,
            """SELECT v.edge_id AS k, v.kind::text AS kind, v.ref_id AS id, v.url, v.from_db
               FROM evidence v JOIN edge e ON e.id = v.edge_id WHERE e.snapshot_id = %s
               ORDER BY v.edge_id, v.kind, v.ref_id COLLATE "C" """,
            sid,
        ),
        "locations": _group(
            conn,
            """SELECT p.primary_id AS k, l.name, l.cc_go AS go, l.topology, l.orientation,
                      l.molecule, l.note, l.basis, l.evidence
               FROM protein_location l JOIN entity p ON p.id = l.entity_id
               WHERE p.snapshot_id = %s
                 AND EXISTS (SELECT 1 FROM edge e WHERE e.target_entity = p.id)
               ORDER BY l.id""",
            sid,
        ),
        "organs": _group(
            conn,
            """SELECT p.primary_id AS k, o.organ_uberon AS ub, o.pmids, o.tier::text AS tier,
                      o.source_db, o.source_record_id
               FROM protein_organ o JOIN entity p ON p.id = o.entity_id
               WHERE p.snapshot_id = %s ORDER BY p.primary_id, o.organ_uberon""",
            sid,
        ),
        "gaps": _group(
            conn,
            """SELECT inchikey AS k, reason, source_db, source_record_id, target_id, target_name,
                      target_type, target_organism, description, member
               FROM mechanism_gap WHERE snapshot_id = %s
               ORDER BY inchikey, source_record_id, member""",
            sid,
        ),
        "names_zh": _group(
            conn,
            """SELECT DISTINCT c.inchikey AS k, s.term_raw COLLATE "C" AS name
               FROM synonym s JOIN compound c ON c.id = s.compound_id
               JOIN entity e ON e.snapshot_id = c.snapshot_id AND e.type = 'compound'
                 AND e.primary_id = c.inchikey
               WHERE c.snapshot_id = %s AND s.source_db = 'wikidata' AND NOT s.is_cas
               ORDER BY 1, 2""",
            sid,
        ),
    }


def _protein_node(p: dict, classes: list[str], data: dict) -> dict:
    accession = p["accession"]
    # 序列模型预测的定位按 R1 不展示，但要说明有这类记录（见 DECISIONS.md）
    every = data["locations"].get(accession, [])
    shown = [x for x in every if x["basis"] != "sequence_model"]
    return {
        "id": accession,
        "kind": "target",
        "zh": None,
        "en": p["name_en"],
        "symbol": p["xrefs"].get("gene_symbol"),
        "cls": classes,
        "ids": {"uniprot": accession, **p["xrefs"]},
        "organs": data["organs"].get(accession, []),
        "locations": shown,
        "locations_withheld": len(every) - len(shown),
        "pdb_ids": p["pdb_ids"],
        "tier": p["tier"],
        "source_db": p["source_db"],
        "source_record_id": p["source_record_id"],
    }


def build_slice(sid: str, inchikey: str, edges: list[dict], data: dict) -> dict:
    c = data["compounds"][inchikey]
    classes = defaultdict(set)
    out_edges = []
    for e in edges:
        cls = CLASS_KEY[e["class"]]
        classes[e["target"]].add(cls)
        sources, refs = data["sources"][e["id"]], data["refs"][e["id"]]
        out_edges.append(
            {
                "id": f"{inchikey}|{e['target']}|{e['interaction']}",
                "s": inchikey,
                "t": e["target"],
                "cls": cls,
                "label": e["interaction"],
                "tier": e["tier"],
                "conflict": e["conflict_flag"],
                "source_db": sources[0]["source_db"],
                "source_record_id": sources[0]["source_record_id"],
                "share_alike": any(s["share_alike"] for s in sources),
                "sources": sources,
                "refs": refs,
                "has_literature": any(r["kind"] != "db_record" for r in refs),
            }
        )
    organs = defaultdict(set)
    for accession, found in classes.items():
        for o in data["organs"].get(accession, []):
            organs[o["ub"]] |= found
    ids = {"inchikey": inchikey, "chembl": c["source_record_id"]}
    if c["pubchem_cids"]:
        ids["pubchem_cid"] = c["pubchem_cids"]
    compound = {
        "id": inchikey,
        "kind": "compound",
        "en": c["name_en"],
        "ids": ids,
        "tier": c["tier"],
        "source_db": c["source_db"],
        "source_record_id": c["source_record_id"],
    }
    nodes = [compound] + [
        _protein_node(data["proteins"][a], sorted(found), data)
        for a, found in sorted(classes.items())
    ]
    names_zh = [r["name"] for r in data["names_zh"].get(inchikey, [])]
    used = {c["source_db"], "uniprot", *(["wikidata"] if names_zh else [])}
    used |= {"wikidata"} if c["inchikey_source"] == "wikidata" else set()
    used |= {s["source_db"] for e in out_edges for s in e["sources"]}
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_version": sid,
        "licenses": {db: LICENSES[db] for db in sorted(used)},
        "molecule": {
            "zh_names": names_zh,
            "en": c["name_en"],
            "ids": ids,
            "inchikey_source": c["inchikey_source"],
        },
        "organs": [{"ub": ub, "cls": sorted(found)} for ub, found in sorted(organs.items())],
        "nodes": nodes,
        "edges": out_edges,
        "gaps": [{"reason": "source_not_integrated", "class": k} for k in NOT_INTEGRATED]
        + data["gaps"].get(inchikey, []),
    }


def write_slices(conn, sid: str, out: Path) -> int:
    """先写到临时目录再整体替换，避免新旧切片混在一起。"""
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    data = _load(conn, sid)
    by_compound = defaultdict(list)
    for e in data["edges"]:
        by_compound[e["inchikey"]].append(e)
    tmp = out.with_name(out.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    count = 0
    for inchikey, edges in by_compound.items():
        if not any(e["tier"] == "A" for e in edges):
            continue
        s = build_slice(sid, inchikey, edges, data)
        text = json.dumps(s, ensure_ascii=False, separators=(",", ":"))
        (tmp / f"{inchikey}.json").write_text(text + "\n", encoding="utf-8")
        count += 1
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    return count
