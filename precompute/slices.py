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

SCHEMA_VERSION = 2
# 前端的四条泳道。转运与代谢同属"分子被身体怎么处理"，并为一条
CLASS_KEY = {
    "metabolism": "met",
    "transport": "met",
    "pharmacodynamics": "pd",
    "toxicology": "tox",
    "other": "other",
}
# 本快照没有接入这些内容的来源。是"未接入"，不是"查过但没有记录"（R2）
NOT_INTEGRATED = ("toxicology",)
LICENSES = {
    "chembl": {"license": "CC BY-SA 3.0", "share_alike": True},
    "uniprot": {"license": "CC BY 4.0", "share_alike": False},
    "wikidata": {"license": "CC0", "share_alike": False},
    "reactome": {
        "license": "CC0",
        "share_alike": False,
        "cite": "https://reactome.org/cite",
    },
    "pharmgkb": {
        "license": "CC BY-SA 4.0",
        "share_alike": True,
        "no_sale": True,
        "cite": "https://www.clinpgx.org/page/citingClinpgx",
    },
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
           -- 排序必须唯一：同一对分子在不同通路类别下可以各有一条边
           ORDER BY c.primary_id, p.primary_id, e.interaction, e.class""",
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
                   FROM entity p
                   WHERE p.snapshot_id = %s AND p.type = 'protein'
                     AND (EXISTS (SELECT 1 FROM edge e WHERE e.target_entity = p.id)
                          OR EXISTS (SELECT 1 FROM reaction_participant x
                                     WHERE x.entity_id = p.id))""",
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
                 AND (EXISTS (SELECT 1 FROM edge e WHERE e.target_entity = p.id)
                      OR EXISTS (SELECT 1 FROM reaction_participant x WHERE x.entity_id = p.id))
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
        "reactions": {
            r["id"]: r
            for r in cur.execute(
                """SELECT r.id, r.source_db, r.source_record_id, r.pathway_id, r.pathway_name,
                          r.kind, r.class::text AS class, r.organ_uberon AS organ, r.pathway_path,
                          r.organ_basis, r.cell_type_cl, r.cell_type_raw, r.tier::text AS tier,
                          r.share_alike, r.no_sale, r.description
                   FROM reaction r WHERE r.snapshot_id = %s
                   ORDER BY r.source_db, r.source_record_id""",
                (sid,),
            )
        },
        "parts": _group(
            conn,
            """SELECT p.reaction_id AS k, p.role, e.type::text AS type, e.primary_id,
                      e.name_en, e.xrefs, p.source_name
               FROM reaction_participant p JOIN entity e ON e.id = p.entity_id
               JOIN reaction r ON r.id = p.reaction_id AND r.source_db = p.source_db
               WHERE r.snapshot_id = %s ORDER BY p.reaction_id, p.role, e.primary_id""",
            sid,
        ),
        "reaction_refs": _group(
            conn,
            """SELECT v.reaction_id AS k, v.kind::text AS kind, v.ref_id AS id, v.url, v.from_db
               FROM reaction_evidence v JOIN reaction r ON r.id = v.reaction_id
               WHERE r.snapshot_id = %s ORDER BY v.reaction_id, v.kind, v.ref_id COLLATE "C" """,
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


def _reaction(rid: int, data: dict) -> dict:
    """一步反应：参与者按角色列出，证据逐条带来源。"""
    r = data["reactions"][rid]
    refs = data["reaction_refs"].get(rid, [])
    return {
        "id": r["source_record_id"],
        "kind": r["kind"],
        "cls": CLASS_KEY[r["class"]],
        "pathway": {
            "id": r["pathway_id"],
            "name": r["pathway_name"],
            # 来源库自己的层级，顶层在前；来源库没有层级时为空
            "path": r["pathway_path"],
        },
        "organ": r["organ"],
        "organ_basis": r["organ_basis"],
        "cell_type": r["cell_type_raw"],
        "cell_type_cl": r["cell_type_cl"],
        "tier": r["tier"],
        "source_db": r["source_db"],
        "source_record_id": r["source_record_id"],
        "share_alike": r["share_alike"],
        "no_sale": r["no_sale"],
        "description": r["description"],
        "parts": [
            {
                "role": p["role"],
                "id": p["primary_id"],
                "kind": p["type"],
                # 来源库没给名称时 entity.name_en 是记录号，这时用 PharmGKB 的原名
                "en": p["source_name"]
                if p["name_en"]
                == (data["compounds"].get(p["primary_id"]) or {}).get("source_record_id")
                else p["name_en"],
                "symbol": (p["xrefs"] or {}).get("gene_symbol"),
                "source_name": p["source_name"],
            }
            for p in data["parts"].get(rid, [])
        ],
        "refs": refs,
        "has_literature": any(x["kind"] != "db_record" for x in refs),
    }


def cross_source(inchikey: str, reactions: list[dict]) -> None:
    """标出两个来源对同一个转化的记录，以及方向相反的记录（M2 · P6）。

    只按"这个分子变成了什么"比对，不合并记录，也不忽略任何参与者：
    说的是"两个来源都记录了 X → Y"，这两条记录各自原样保留。

    方向相反不等于谁错了：雌酮与雌二醇这类互变反应，两个来源各记一个方向都对。
    所以只陈述"方向相反"，判断留给看的人（R1）。
    """

    def side(x, role):
        return {p["id"] for p in x["parts"] if p["role"] == role and p["kind"] == "compound"}

    for a in reactions:
        a.setdefault("agrees_with", [])
        a.setdefault("opposite_direction", [])
    for i, a in enumerate(reactions):
        for b in reactions[i + 1 :]:
            if a["source_db"] == b["source_db"]:
                continue
            shared = side(a, "product") & side(b, "product")
            if inchikey in side(a, "substrate") & side(b, "substrate") and shared:
                for x, y in ((a, b), (b, a)):
                    x["agrees_with"].append(
                        {"source_db": y["source_db"], "id": y["id"], "products": sorted(shared)}
                    )
            # 甲说 X → Y，乙说 Y → X：两条都留下并标明方向相反，不替来源判断对错
            opposite = side(a, "substrate") & side(b, "product") and side(a, "product") & side(
                b, "substrate"
            )
            if opposite and inchikey in side(a, "substrate") | side(a, "product"):
                for x, y in ((a, b), (b, a)):
                    x["opposite_direction"].append({"source_db": y["source_db"], "id": y["id"]})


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
    reactions = [_reaction(rid, data) for rid in sorted(data["by_compound"].get(inchikey, ()))]
    cross_source(inchikey, reactions)
    organs = defaultdict(set)
    for accession, found in classes.items():
        for o in data["organs"].get(accession, []):
            organs[o["ub"]] |= found
    # 反应的器官来自来源库或细胞类型本体，与蛋白表达无关，两者都算
    for x in reactions:
        if x["organ"]:
            organs[x["organ"]].add(x["cls"])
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
    for x in reactions:
        for p in x["parts"]:
            if p["kind"] == "protein":
                classes.setdefault(p["id"], set()).add(x["cls"])
    nodes = [compound] + [
        _protein_node(data["proteins"][a], sorted(found), data)
        for a, found in sorted(classes.items())
        if a in data["proteins"]
    ]
    # 反应里的其他化合物（代谢物等）也要有节点，否则前端只有名字没有标识符
    seen = {inchikey}
    for x in reactions:
        for p in x["parts"]:
            if p["kind"] != "compound" or p["id"] in seen:
                continue
            seen.add(p["id"])
            other = data["compounds"].get(p["id"])
            # 来源库没给名称时 entity.name_en 是记录号，这时用 PharmGKB 的原名
            named = other and other["name_en"] != other["source_record_id"]
            nodes.append(
                {
                    "id": p["id"],
                    "kind": "metabolite",
                    "en": other["name_en"] if named else p["source_name"],
                    "ids": {"inchikey": p["id"], "chembl": (other or {}).get("source_record_id")},
                    "cls": [x["cls"]],
                    "tier": (other or {}).get("tier", "A"),
                    "source_db": (other or {}).get("source_db"),
                    "source_record_id": (other or {}).get("source_record_id"),
                    "zh_names": [n["name"] for n in data["names_zh"].get(p["id"], [])],
                }
            )
    names_zh = [r["name"] for r in data["names_zh"].get(inchikey, [])]
    used = {c["source_db"], "uniprot", *(["wikidata"] if names_zh else [])}
    used |= {"wikidata"} if c["inchikey_source"] == "wikidata" else set()
    used |= {s["source_db"] for e in out_edges for s in e["sources"]}
    used |= {x["source_db"] for x in reactions}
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
        # 这个分子碰到的顶层通路，按来源库的层级
        "top_pathways": sorted(
            {x["pathway"]["path"][0] for x in reactions if x["pathway"]["path"]}
        ),
        "nodes": nodes,
        "edges": out_edges,
        "reactions": reactions,
        # 已接入的来源查过但没有记录，与"尚未接入"是两回事（R2）
        "no_record": sorted(
            {"met"} - {x["cls"] for x in reactions} - {e["cls"] for e in out_edges}
        ),
        "gaps": [{"reason": "source_not_integrated", "class": k} for k in NOT_INTEGRATED]
        + data["gaps"].get(inchikey, []),
    }


def write_slices(conn, sid: str, out: Path) -> int:
    """先写到临时目录再整体替换，避免新旧切片混在一起。"""
    data = _load(conn, sid)
    by_compound = defaultdict(list)
    for e in data["edges"]:
        by_compound[e["inchikey"]].append(e)
    # 反应按参与的化合物归档，酶与转运体不算（它们不是这一步的主角）
    in_reactions = defaultdict(set)
    for rid, parts in data["parts"].items():
        for p in parts:
            if p["type"] == "compound" and p["role"] in ("substrate", "product"):
                in_reactions[p["primary_id"]].add(rid)
    data["by_compound"] = in_reactions
    tmp = out.with_name(out.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    count = 0
    for inchikey in sorted(set(by_compound) | set(in_reactions)):
        edges = by_compound.get(inchikey, [])
        if not any(e["tier"] == "A" for e in edges) and not in_reactions.get(inchikey):
            continue
        if inchikey not in data["compounds"]:
            continue
        s = build_slice(sid, inchikey, edges, data)
        text = json.dumps(s, ensure_ascii=False, separators=(",", ":"))
        (tmp / f"{inchikey}.json").write_text(text + "\n", encoding="utf-8")
        count += 1
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    return count
