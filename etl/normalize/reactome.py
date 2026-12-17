"""M2 · P5：Reactome 人类 BioPAX → reaction / reaction_participant / reaction_evidence。

只取 Reactome 主库，不碰 FI Network（CLAUDE.md §2）。
交叉引用只认白名单内的库：UniProt、ChEBI、GENE ONTOLOGY、Reactome、Pubmed。
**KEGG COMPOUND 之类的编号一律丢弃**，不入库也不用作映射（R5）。

小分子走 ChEBI → UniChem → ChEMBL → 本快照的 InChIKey；蛋白走 UniProt。
复合物没有单一标识符，按 R2 记入缺口，不拆开当成它的某个成员。
"""

from __future__ import annotations

import gzip
from pathlib import Path

from lxml import etree

SOURCE = "reactome"
BP = "{http://www.biopax.org/release/biopax-level3.owl#}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
# 只认这些库的交叉引用。不在表里的（如 KEGG 的 COMPOUND）直接丢弃
XREF_DBS = {"UniProt", "ChEBI", "GENE ONTOLOGY", "Reactome", "Pubmed"}
REACTION_TAGS = {f"{BP}BiochemicalReaction", f"{BP}Transport", f"{BP}Degradation"}
ENTITY_TAGS = {
    f"{BP}Protein",
    f"{BP}SmallMolecule",
    f"{BP}Complex",
    f"{BP}PhysicalEntity",
    f"{BP}Dna",
    f"{BP}Rna",
    f"{BP}DnaRegion",
    f"{BP}RnaRegion",
}
KIND = {
    f"{BP}BiochemicalReaction": "conversion",
    f"{BP}Transport": "transport",
    f"{BP}Degradation": "conversion",
}


def _id(el) -> str:
    return el.get(f"{RDF}ID") or el.get(f"{RDF}about", "").lstrip("#")


def _refs(el, tag: str) -> list[str]:
    return [x.get(f"{RDF}resource", "").lstrip("#") for x in el.findall(f"{BP}{tag}")]


def _text(el, tag: str) -> str | None:
    found = el.find(f"{BP}{tag}")
    return found.text if found is not None else None


def parse(path: Path) -> dict:
    """一次扫完，只留下需要的部分。文件约 3.8M 行，边读边清。"""
    out = {
        "xref": {},  # id → (db, 值)
        "location": {},  # CellularLocationVocabulary id → (GO id, 词)
        "ref": {},  # EntityReference id → (库, 值)
        "entity": {},  # PhysicalEntity id → dict
        "reaction": {},  # 反应 id → dict
        "catalysis": [],  # (controller, controlled, 控制类型)
        "pathway": {},  # 通路 id → dict
    }
    with gzip.open(path, "rb") as f:
        for _, el in etree.iterparse(f, events=("end",)):
            tag = el.tag
            if tag in (f"{BP}UnificationXref", f"{BP}RelationshipXref", f"{BP}PublicationXref"):
                db = _text(el, "db")
                if db in XREF_DBS:
                    out["xref"][_id(el)] = (db, _text(el, "id"))
            elif tag == f"{BP}CellularLocationVocabulary":
                out["location"][_id(el)] = (_refs(el, "xref"), _text(el, "term"))
            elif tag in (f"{BP}ProteinReference", f"{BP}SmallMoleculeReference"):
                out["ref"][_id(el)] = _refs(el, "xref")
            elif tag in ENTITY_TAGS:
                out["entity"][_id(el)] = {
                    "tag": tag.removeprefix(BP),
                    "name": _text(el, "displayName"),
                    "ref": (_refs(el, "entityReference") or [None])[0],
                    "loc": (_refs(el, "cellularLocation") or [None])[0],
                    "xref": _refs(el, "xref"),
                    # 复合物的成分，以及"蛋白集合"的成员（Reactome 的 EntitySet）
                    "components": _refs(el, "component") + _refs(el, "memberPhysicalEntity"),
                }
            elif tag in REACTION_TAGS:
                out["reaction"][_id(el)] = {
                    "kind": KIND[tag],
                    "name": _text(el, "displayName"),
                    "left": _refs(el, "left"),
                    "right": _refs(el, "right"),
                    "xref": _refs(el, "xref"),
                    "comments": [c.text for c in el.findall(f"{BP}comment") if c.text],
                }
            elif tag == f"{BP}Pathway":
                out["pathway"][_id(el)] = {
                    "name": _text(el, "displayName"),
                    "components": _refs(el, "pathwayComponent"),
                    "xref": _refs(el, "xref"),
                }
            elif tag in (f"{BP}Catalysis", f"{BP}Control", f"{BP}TemplateReactionRegulation"):
                for controlled in _refs(el, "controlled"):
                    for controller in _refs(el, "controller"):
                        out["catalysis"].append(
                            (controller, controlled, _text(el, "controlType") or "CATALYSIS")
                        )
            else:
                continue
            el.clear()
    return out


def _value(data: dict, ids: list[str], db: str) -> str | None:
    for x in ids:
        found = data["xref"].get(x)
        if found and found[0] == db:
            return found[1]
    return None


def stable_id(data: dict, ids: list[str]) -> str | None:
    """Reactome 的 stId，如 R-HSA-163680。"""
    value = _value(data, ids, "Reactome")
    return value if value and value.startswith("R-") else None


def entity_key(data: dict, eid: str) -> tuple[str, str] | tuple[None, str]:
    """返回 (类型, 主键) 或 (None, 说明不了的原因)。"""
    e = data["entity"].get(eid)
    if e is None:
        return None, "unknown_entity"
    if e["tag"] == "Complex":
        return None, "complex"
    refs = data["ref"].get(e["ref"] or "", [])
    if accession := _value(data, refs, "UniProt"):
        return "protein", accession
    if chebi := _value(data, refs, "ChEBI"):
        # UniChem 的 ChEBI 列带 CHEBI: 前缀，统一成同一种写法
        return "chebi", chebi if chebi.startswith("CHEBI:") else f"CHEBI:{chebi}"
    return None, "no_identifier"


def compartment(data: dict, eids: list[str]) -> tuple[str | None, str | None]:
    """参与者都在同一个区室时才算；不同则留空，不挑一个。"""
    seen = {data["entity"][e]["loc"] for e in eids if e in data["entity"]}
    seen.discard(None)
    if len(seen) != 1:
        return None, None
    xrefs, term = data["location"][seen.pop()]
    return _value(data, xrefs, "GENE ONTOLOGY"), term


def read_chebi_map(raw: Path) -> dict[str, str]:
    """UniChem：ChEBI → ChEMBL。"""
    out: dict[str, str] = {}
    with gzip.open(raw / "unichem" / "src1src7.txt.gz", "rt") as f:
        header = next(f)
        if not header.startswith("From src:'1'\tTo src:'7'"):
            raise ValueError(f"unichem src1src7: unexpected header {header!r}")
        for line in f:
            chembl, chebi = line.rstrip("\n").split("\t")[:2]
            out[chebi] = chembl
    return out


def pathway_of(data: dict) -> dict[str, list[str]]:
    """反应 → 它所属的通路（可能多条）。通路之间的层级也在 pathwayComponent 里。"""
    out: dict[str, list[str]] = {}
    for pid, p in data["pathway"].items():
        for c in p["components"]:
            out.setdefault(c, []).append(pid)
    return out


def top_level(data: dict, parents: dict[str, list[str]], node: str) -> list[str]:
    """沿 pathwayComponent 向上找到最顶层的通路，Reactome 自己的分类就在那里。"""
    seen, tops, queue = set(), [], [node]
    while queue:
        x = queue.pop()
        if x in seen:
            continue
        seen.add(x)
        up = parents.get(x, [])
        if not up and x != node:
            tops.append(x)
        queue += up
    return sorted(tops)


def pathway_path(data: dict, parents: dict[str, list[str]], node: str) -> list[str]:
    """从最顶层到直接所属的一条通路链（名称）。有多条上级时取第一条，顺序由 ID 决定。

    这是来源库自己的层级，原样取用，不归并也不改写。
    """
    chain, seen = [], set()
    at = node
    while True:
        up = sorted(parents.get(at, []))
        if not up or up[0] in seen:
            break
        at = up[0]
        seen.add(at)
        name = data["pathway"].get(at, {}).get("name")
        if name:
            chain.append(name)
        if len(chain) > 12:
            break
    return list(reversed(chain))


# Reactome 自己的顶层通路就是它的分类，直接采用，不另行判断
TOP_CLASS = {"Metabolism": "metabolism", "Transport of small molecules": "transport"}
GAPS = {
    "complex": "participant_without_identifier",
    "no_identifier": "participant_without_identifier",
    "unknown_entity": "participant_without_identifier",
}


def build(raw: Path, chembl_to_key: dict[str, str]) -> tuple[list[dict], list[dict], dict]:
    """返回 (反应, 缺口, 统计)。chembl_to_key 由调用方从本快照的 compound 表给出。"""
    data = parse(raw / SOURCE / "homo_sapiens.owl.gz")
    chebi_to_chembl = read_chebi_map(raw)
    parents = pathway_of(data)
    catalysts: dict[str, list[tuple[str, str]]] = {}
    for controller, controlled, kind in data["catalysis"]:
        catalysts.setdefault(controlled, []).append((controller, kind))

    stats: dict[str, int] = {"reactions_in_source": len(data["reaction"])}
    out, gaps = [], []

    def gap(r, stid, reason, detail=None):
        gaps.append(
            {
                "pathway_id": stid or "-",
                "pathway_name": r["name"],
                "reason": reason,
                "detail": r["name"],
                "participant": detail,
            }
        )
        stats[f"gap_{reason}"] = stats.get(f"gap_{reason}", 0) + 1

    for rid, r in data["reaction"].items():
        stid = stable_id(data, r["xref"])
        xrefs = [data["xref"].get(x) for x in r["xref"]]
        pmids = [v[1] for v in xrefs if v and v[0] == "Pubmed"]
        if not stid:
            gap(r, None, "participant_without_identifier", "reaction has no Reactome stId")
            continue
        if not pmids:
            gap(r, stid, "no_evidence")
            continue
        parts, dropped = [], set()
        for side, role in (("left", "substrate"), ("right", "product")):
            for eid in r[side]:
                kind, value = entity_key(data, eid)
                name = (data["entity"].get(eid) or {}).get("name") or eid
                if kind == "protein":
                    parts.append((role, "protein", value, name))
                elif kind == "chebi":
                    key = chembl_to_key.get(chebi_to_chembl.get(value, ""), "")
                    if key:
                        parts.append((role, "compound", key, name))
                    else:
                        dropped.add(("chebi", name))
                else:
                    dropped.add((value, name))
        enzyme_role = "transporter" if r["kind"] == "transport" else "enzyme"
        for controller, _kind in catalysts.get(rid, []):
            kind, value = entity_key(data, controller)
            name = (data["entity"].get(controller) or {}).get("name") or controller
            if kind == "protein":
                parts.append((enzyme_role, "protein", value, name))
                continue
            # 来源库常把酶记成复合物（如 CYP2E1 与血红素）。按展开家族的同一条规则取其蛋白成员，
            # 并保留复合物的名字，说明来源记的是整个复合物
            members = members_of(data, controller) if kind is None else []
            for accession, member in members:
                parts.append((enzyme_role, "protein", accession, f"{name} · {member}"))
            if not members:
                dropped.add((value, name))
        if not any(p[0] in ("substrate", "product") for p in parts):
            gap(
                r, stid, "participant_without_identifier", sorted(n for _, n in dropped)[:1] or None
            )
            continue
        for why, name in sorted(dropped):
            gap(r, stid, GAPS.get(why, "participant_without_identifier"), name[:200])
        go, term = compartment(data, r["left"] + r["right"])
        tops = [data["pathway"][t]["name"] for t in top_level(data, parents, rid)]
        klass = next((TOP_CLASS[t] for t in tops if t in TOP_CLASS), "other")
        names = [data["pathway"][p]["name"] for p in parents.get(rid, [])]
        out.append(
            {
                "source_record_id": stid,
                "pathway_id": stable_id(data, data["pathway"][parents[rid][0]]["xref"]) or stid
                if parents.get(rid)
                else stid,
                "pathway_name": names[0] if names else (tops[0] if tops else r["name"]),
                "pathway_path": pathway_path(data, parents, rid),
                "kind": r["kind"],
                "class": klass,
                "cc_go": [go] if go else [],
                "cc_term": term,
                "description": r["name"],
                "participants": parts,
                "pmids": sorted(set(pmids)),
            }
        )
    stats["reactions"] = len(out)
    stats["with_compartment"] = sum(1 for x in out if x["cc_go"])
    stats["gaps"] = len(gaps)
    return out, gaps, stats


def members_of(data: dict, eid: str, depth: int = 4) -> list[tuple[str, str]]:
    """复合物或蛋白集合里的蛋白成员，逐层展开。与 ChEMBL 把蛋白家族展开到成员是同一条规则。

    返回 [(UniProt, 成员名)]。整体的名字由调用方保留，用于说明来源记的是复合物或集合。
    """
    out, seen, queue = [], set(), [(eid, depth)]
    while queue:
        x, left = queue.pop()
        if x in seen or left < 0:
            continue
        seen.add(x)
        kind, value = entity_key(data, x)
        if kind == "protein":
            out.append((value, (data["entity"].get(x) or {}).get("name") or value))
        elif e := data["entity"].get(x):
            queue += [(c, left - 1) for c in e.get("components", ())]
    return sorted(set(out))


def load_reactome(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    """只收至少有一个小分子参与者的反应：其余反应没有可查询的分子，永远不会出现在切片里。"""
    with conn.cursor() as cur:
        chembl_to_key = dict(
            cur.execute(
                "SELECT source_record_id, inchikey FROM compound WHERE snapshot_id = %s",
                (snapshot_id,),
            ).fetchall()
        )
    reactions, gaps, stats = build(raw, chembl_to_key)
    kept = [r for r in reactions if any(p[1] == "compound" for p in r["participants"])]
    stats["without_small_molecule"] = len(reactions) - len(kept)

    with conn.cursor() as cur:
        for table in ("reaction_participant", "reaction_evidence"):
            cur.execute(
                f"DELETE FROM {table} x USING reaction r"
                f" WHERE x.reaction_id = r.id AND x.source_db = %s AND r.snapshot_id = %s",
                (SOURCE, snapshot_id),
            )
        cur.execute(
            "DELETE FROM reaction WHERE source_db = %s AND snapshot_id = %s", (SOURCE, snapshot_id)
        )
        cur.execute(
            "DELETE FROM reaction_gap WHERE source_db = %s AND snapshot_id = %s",
            (SOURCE, snapshot_id),
        )
        cur.execute(
            """INSERT INTO entity (snapshot_id, type, primary_id, name_en, source_db,
                                   source_record_id, tier)
               SELECT %s, 'compound', c.inchikey, coalesce(c.name_en, c.source_record_id),
                      c.source_db, c.source_record_id, 'A'
               FROM compound c WHERE c.snapshot_id = %s AND c.inchikey = ANY(%s)
               ON CONFLICT (snapshot_id, type, primary_id) DO NOTHING""",
            (
                snapshot_id,
                snapshot_id,
                sorted({p[2] for r in kept for p in r["participants"] if p[1] == "compound"}),
            ),
        )
        cur.execute(
            "SELECT type::text, primary_id, id FROM entity WHERE snapshot_id = %s", (snapshot_id,)
        )
        ids = {(t, p): i for t, p, i in cur.fetchall()}

        loaded = 0
        for r in sorted(kept, key=lambda x: x["source_record_id"]):
            missing = [p for p in r["participants"] if (p[1], p[2]) not in ids]
            for _role, kind, value, name in missing:
                reason = (
                    "participant_not_in_snapshot" if kind == "compound" else "enzyme_not_in_uniprot"
                )
                gaps.append(
                    {
                        "pathway_id": r["pathway_id"],
                        "pathway_name": r["pathway_name"],
                        "reason": reason,
                        "detail": r["description"],
                        "participant": f"{name} ({value})"[:200],
                    }
                )
                stats[f"db_gap_{reason}"] = stats.get(f"db_gap_{reason}", 0) + 1
            parts = [p for p in r["participants"] if (p[1], p[2]) in ids]
            if not any(p[0] in ("substrate", "product") for p in parts):
                stats["db_dropped"] = stats.get("db_dropped", 0) + 1
                continue
            rid = cur.execute(
                """INSERT INTO reaction (snapshot_id, source_db, source_record_id, pathway_id,
                     pathway_name, kind, class, cc_go, pathway_path, tier, share_alike, no_sale,
                     description)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'A', false, false, %s)
                   RETURNING id""",
                (
                    snapshot_id,
                    SOURCE,
                    r["source_record_id"],
                    r["pathway_id"],
                    r["pathway_name"],
                    r["kind"],
                    r["class"],
                    r["cc_go"],
                    r["pathway_path"],
                    r["description"],
                ),
            ).fetchone()[0]
            cur.executemany(
                "INSERT INTO reaction_participant VALUES (%s, %s, %s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                [(rid, SOURCE, role, ids[k, v], name, None) for role, k, v, name in parts],
            )
            cur.executemany(
                """INSERT INTO reaction_evidence (reaction_id, source_db, kind, ref_id, from_db,
                                                  url)
                   VALUES (%s, %s, 'pmid', %s, %s, %s) ON CONFLICT DO NOTHING""",
                [
                    (rid, SOURCE, p, SOURCE, f"https://pubmed.ncbi.nlm.nih.gov/{p}/")
                    for p in r["pmids"]
                ],
            )
            loaded += 1
        cur.executemany(
            """INSERT INTO reaction_gap (snapshot_id, source_db, pathway_id, pathway_name, reason,
                                         detail, participant)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [
                (snapshot_id, SOURCE, g["pathway_id"], g["pathway_name"], g["reason"])
                + (g["detail"], g["participant"])
                for g in gaps
            ],
        )
    stats["loaded"] = loaded
    stats["gaps"] = len(gaps)
    return stats
