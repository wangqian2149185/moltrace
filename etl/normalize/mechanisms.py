"""T3：ChEMBL drug_mechanism → 药效学边（A 级）。

- 边挂在母体上；记录原本属于哪个盐型保留在 edge_source.molecule_record_id
- interaction 直接取 action_type 原词
- 靶点为家族/复合物时按 target_components 展开到人类 reviewed 蛋白，原始靶点保留在 edge_source
- 画不成边的记录写入 mechanism_gap 并注明原因
"""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from pathlib import Path

from psycopg.types.json import Jsonb

from etl.normalize.compounds import read_table

SOURCE = "chembl"

# R3 认可的证据类型。不在表内的引用（百科、书号、专家意见、未授权库的链接等）不作证据
REF_KINDS = {
    "PubMed": "pmid",
    "PMC": "pmcid",
    "DOI": "doi",
    "Patent": "patent",
    "FDA": "regulatory",
    "DailyMed": "regulatory",  # FDA 批准的说明书
    "EMA": "regulatory",
    "HMA": "regulatory",
    "PMDA": "regulatory",
}
HUMAN = "Homo sapiens"


def read_proteins(path: Path) -> dict[str, dict]:
    """UniProt 人类 reviewed 条目：{accession: {name, xrefs}}。"""
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            xrefs = {"uniprot_id": e["uniProtkbId"]}
            genes = e.get("genes") or [{}]
            if symbol := genes[0].get("geneName", {}).get("value"):
                xrefs["gene_symbol"] = symbol
            name = e["proteinDescription"]["recommendedName"]["fullName"]["value"]
            out[e["primaryAccession"]] = {"name": name, "xrefs": xrefs}
    return out


def classify(mech: dict, target: dict | None, members: list[dict]) -> str | None:
    """整条记录无法成边的原因；None 表示可以展开。"""
    if target is None:
        return "no_target_in_source"
    if mech["action_type"] is None:
        return "no_action_type"
    proteins = [m for m in members if m["component_type"] == "PROTEIN"]
    if "PROTEIN" not in target["target_type"] and target["target_type"] != "SELECTIVITY GROUP":
        return "target_not_protein"
    if target["organism"] != HUMAN:
        return "target_not_human"
    if not proteins:
        return "target_without_members"
    return None


def load_mechanisms(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    chembl = raw / "chembl"

    def table(name: str):
        return read_table(chembl / f"{name}.jsonl.gz")

    proteins = read_proteins(raw / "uniprot" / "human_reviewed.jsonl.gz")
    targets = {r["tid"]: r for r in table("target_dictionary")}
    components = {r["component_id"]: r for r in table("component_sequences")}
    members: dict[str, list[dict]] = defaultdict(list)
    for r in table("target_components"):
        c = components[r["component_id"]]
        members[r["tid"]].append(
            {
                "accession": c["accession"],
                "component_type": c["component_type"],
                "homologue": r["homologue"] != "0",
            }
        )
    variants = {r["variant_id"]: r["mutation"] for r in table("variant_sequences")}
    mechanisms = list(table("drug_mechanism"))
    refs: dict[str, list[dict]] = defaultdict(list)
    for r in table("mechanism_refs"):
        refs[r["mec_id"]].append(r)

    used = {m["molregno"] for m in mechanisms}
    chembl_id = {
        r["molregno"]: r["chembl_id"] for r in table("molecule_dictionary") if r["molregno"] in used
    }
    by_record = {
        r[0]: r
        for r in conn.execute(
            """SELECT c.source_record_id, coalesce(p.inchikey, c.inchikey),
                      coalesce(p.name_en, c.name_en), coalesce(p.source_record_id,
                      c.source_record_id), coalesce(p.pubchem_cids, c.pubchem_cids)
               FROM compound c LEFT JOIN compound p
                 ON p.snapshot_id = c.snapshot_id AND p.inchikey = c.parent_inchikey
               WHERE c.snapshot_id = %s AND c.source_record_id = ANY(%s)""",
            (snapshot_id, list(chembl_id.values())),
        )
    }

    stats: dict[str, int] = defaultdict(int)
    gaps: list[tuple] = []
    compounds: dict[str, tuple] = {}
    edges: dict[tuple[str, str, str], dict] = {}
    for m in mechanisms:
        stats["mechanisms"] += 1
        record = chembl_id[m["molregno"]]
        if record not in by_record:
            stats["mechanisms_of_molecules_without_inchikey"] += 1
            continue
        _, key, name, parent_record, cids = by_record[record]
        target = targets.get(m["tid"])
        group = members.get(m["tid"], [])

        def gap(reason: str, member: str | None = None, m=m, key=key, t=target) -> None:
            t = t or {}
            gaps.append(
                (snapshot_id, key, SOURCE, m["mec_id"], reason)
                + (t.get("chembl_id"), t.get("pref_name"), t.get("target_type"))
                + (t.get("organism"), m["mechanism_of_action"], member)
            )
            stats[f"gap_{reason}"] += 1

        if reason := classify(m, target, group):
            gap(reason)
            continue
        group = [x for x in group if x["component_type"] == "PROTEIN"]
        source = (
            (SOURCE, m["mec_id"], True, target["chembl_id"], target["pref_name"])
            + (target["target_type"], len(group), record, m["mechanism_of_action"])
            + (m["mechanism_comment"], variants.get(m["variant_id"]))
            + (None if m["direct_interaction"] is None else m["direct_interaction"] == "1",)
        )
        evidence = {
            (REF_KINDS[r["ref_type"]], r["ref_id"].strip()): r["ref_url"]
            for r in refs[m["mec_id"]]
            if r["ref_type"] in REF_KINDS
        }
        stats["refs_not_accepted_as_evidence"] += sum(
            r["ref_type"] not in REF_KINDS for r in refs[m["mec_id"]]
        )
        for x in group:
            if x["homologue"]:
                gap("member_is_homologue", x["accession"])
                continue
            if x["accession"] not in proteins:
                gap("member_not_in_uniprot", x["accession"])
                continue
            compounds[key] = (name, parent_record, cids)
            e = edges.setdefault(
                (key, x["accession"], m["action_type"]), {"sources": [], "evidence": {}}
            )
            e["sources"].append(source)
            e["evidence"] |= evidence

    _write(conn, snapshot_id, compounds, proteins, edges, gaps, stats)
    return dict(stats)


def _write(conn, snapshot_id, compounds, proteins, edges, gaps, stats) -> None:
    with conn.cursor() as cur:
        # 只清除本 adapter 写入的内容；其他来源对同一条边的支持保留
        scope = "USING edge e WHERE x.edge_id = e.id AND e.snapshot_id = %s"
        args = (snapshot_id, SOURCE)
        cur.execute(f"DELETE FROM evidence x {scope} AND x.from_db = %s", args)
        cur.execute(f"DELETE FROM edge_source x {scope} AND x.source_db = %s", args)
        cur.execute(
            """DELETE FROM edge e WHERE e.snapshot_id = %s AND NOT EXISTS
                 (SELECT 1 FROM edge_source s WHERE s.edge_id = e.id)""",
            (snapshot_id,),
        )
        cur.execute("DELETE FROM mechanism_gap WHERE snapshot_id = %s AND source_db = %s", args)

        used = sorted({accession for _, accession, _ in edges})
        rows = [
            (snapshot_id, "compound", key, name, {"chembl": record, "pubchem_cids": cids})
            + (SOURCE, record)
            for key, (name, record, cids) in sorted(compounds.items())
        ] + [
            (snapshot_id, "protein", a, proteins[a]["name"], proteins[a]["xrefs"], "uniprot", a)
            for a in used
        ]
        cur.executemany(
            """INSERT INTO entity (snapshot_id, type, primary_id, name_en, xrefs, source_db,
                                   source_record_id, tier)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'A')
               ON CONFLICT (snapshot_id, type, primary_id) DO NOTHING""",
            [(*r[:4], Jsonb(r[4]), *r[5:]) for r in rows],
        )
        cur.execute(
            "SELECT type::text, primary_id, id FROM entity WHERE snapshot_id = %s", (snapshot_id,)
        )
        ids = {(t, p): i for t, p, i in cur.fetchall()}
        for (key, accession, action), e in sorted(edges.items()):
            # 边可能已由其他来源建立，此时累加来源与证据
            edge_id = cur.execute(
                """INSERT INTO edge (snapshot_id, source_entity, target_entity, interaction,
                                     class, tier)
                   VALUES (%s, %s, %s, %s, 'pharmacodynamics', 'A')
                   ON CONFLICT (snapshot_id, source_entity, target_entity, interaction)
                   DO UPDATE SET tier = 'A' RETURNING id""",
                (snapshot_id, ids["compound", key], ids["protein", accession], action),
            ).fetchone()[0]
            cur.executemany(
                """INSERT INTO edge_source (edge_id, source_db, source_record_id, share_alike,
                     target_id, target_name, target_type, target_members, molecule_record_id,
                     description, comment, variant, direct_interaction)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(edge_id, *s) for s in e["sources"]],
            )
            evidence = [(k, r, url) for (k, r), url in sorted(e["evidence"].items())]
            if not evidence:
                # 有策展记录、无可接受的文献：证据就是记录本身，UI 须注明没有文献引用
                evidence = [("db_record", s[1], None) for s in e["sources"]]
                stats["edges_with_record_only"] += 1
            cur.executemany(
                """INSERT INTO evidence (edge_id, kind, ref_id, url, from_db)
                   VALUES (%s, %s, %s, %s, %s)""",
                [(edge_id, *x, SOURCE) for x in evidence],
            )
            stats["evidence"] += len(evidence)
        cur.executemany(
            """INSERT INTO mechanism_gap (snapshot_id, inchikey, source_db, source_record_id,
                 reason, target_id, target_name, target_type, target_organism, description, member)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            gaps,
        )
    stats["compounds"] = len(compounds)
    stats["proteins"] = len(used)
    stats["edges"] = len(edges)
