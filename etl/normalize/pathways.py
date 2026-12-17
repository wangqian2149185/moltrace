"""M2 · P4：PharmGKB（ClinPGx）通路 → reaction / reaction_participant / reaction_evidence。

只做确定性映射，不猜：
- 参与者的标识符走 PharmGKB 自己的词表（名称精确匹配到 PA 编号），再由 PA 编号取 UniProt 与 InChI。
  一个名称对应多个 PA 编号时不选，记入缺口
- 器官由细胞类型沿本体向上映射，规则见 DECISIONS.md 2026-12-17
- 每一步至少要有 1 条 PMID，否则记入缺口（R3）
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path

from rdkit import Chem, RDLogger

from etl.normalize.organs import organ_of_cell_type

RDLogger.DisableLog("rdApp.*")
csv.field_size_limit(10**9)

SOURCE = "pharmgkb"
LICENSE = {"share_alike": True, "no_sale": True}

# 来源库原词 → 本库的反应类型。未列出的类型不处理，记入缺口
KINDS = {
    "Biochemical Reaction": "conversion",
    "Conversion": "conversion",
    "Transport": "transport",
}
# 调控不是"底物 → 产物"，写进 edge（分子 → 蛋白），与 ChEMBL 的机制同表
REGULATION = {"Activation": "ACTIVATOR", "Inhibition": "INHIBITOR"}
# 通路文件名的后缀即来源库自己的分类
PK, PD = "Pharmacokinetics", "Pharmacodynamics"


def _tsv(zf: zipfile.ZipFile, name: str) -> list[dict]:
    with zf.open(name) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, "utf-8"), delimiter="\t"))


def _split(value: str) -> list[str]:
    """来源库用逗号分隔多个值，带引号的整体保留。"""
    return [x.strip().strip('"').strip() for x in re.findall(r'"[^"]*"|[^,]+', value or "")]


def inchikey(inchi: str) -> str:
    mol = Chem.MolFromInchi(inchi.strip()) if inchi.strip() else None
    return Chem.MolToInchiKey(mol) if mol is not None else ""


def read_vocabulary(raw: Path) -> dict:
    """PA 编号 → UniProt / InChIKey，以及名称 → PA 编号（同名多义的不收）。"""
    d = raw / SOURCE
    uniprot, keys, names = {}, {}, defaultdict(set)
    with zipfile.ZipFile(d / "genes.zip") as z:
        genes = _tsv(z, next(n for n in z.namelist() if n.endswith(".tsv")))
    for g in genes:
        pa = g["PharmGKB Accession Id"]
        if m := re.search(r"UniProtKB:(\w+)", g["Cross-references"]):
            uniprot[pa] = m.group(1)
        if sym := g["Symbol"].strip():
            names[sym.lower()].add(pa)
    for pack in ("drugs", "chemicals"):
        with zipfile.ZipFile(d / f"{pack}.zip") as z:
            for r in _tsv(z, next(n for n in z.namelist() if n.endswith(".tsv"))):
                pa = r["PharmGKB Accession Id"]
                if key := inchikey(r["InChI"]):
                    keys[pa] = key
                for column in ("Name", "Generic Names", "Trade Names"):
                    for n in _split(r.get(column, "")):
                        names[n.lower()].add(pa)
    return {
        "uniprot": uniprot,
        "inchikey": keys,
        # 同名指向多个条目时留空集合，调用方据此记"名称有歧义"
        "by_name": {n: next(iter(pas)) if len(pas) == 1 else "" for n, pas in names.items()},
    }


def read_pathways(raw: Path) -> list[dict]:
    """展开成每行一步，带上通路 ID、名称与来源库分类。"""
    out = []
    with zipfile.ZipFile(raw / SOURCE / "pathways-tsv.zip") as z:
        for name in sorted(n for n in z.namelist() if n.endswith(".tsv")):
            stem = Path(name).stem
            pid, _, title = stem.partition("-")
            for i, row in enumerate(_tsv(z, name)):
                out.append(
                    {
                        **row,
                        "pathway_id": pid,
                        "pathway_name": title.replace("_", " "),
                        "in_progress": "In_Progress" in title,
                        "pk": title.endswith(PK) or f"{PK}_" in title or f"_{PK}" in title,
                        "pd": PD in title,
                        "row": i,
                    }
                )
    return out


def reaction_class(row: dict, kind: str) -> str:
    """来源库把通路整体标为 PK 或 PD；两者都标时按反应类型分（DECISIONS.md 2026-12-17）。"""
    if row["pk"] and row["pd"]:
        return "metabolism" if kind in ("conversion", "transport") else "pharmacodynamics"
    if row["pk"]:
        return "metabolism"
    if row["pd"]:
        return "pharmacodynamics"
    return "other"


def record_id(row: dict) -> str:
    """来源库的行没有 ID，用内容的摘要，重跑结果一致，与行序无关。"""
    body = "\x1f".join(
        row[k] for k in ("From", "To", "Reaction Type", "Controller", "Control Type", "Cell Type")
    )
    return f"{row['pathway_id']}/{hashlib.sha256(body.encode()).hexdigest()[:12]}"


def build(raw: Path) -> tuple[list[dict], list[dict], list[dict], dict[str, int]]:
    """返回 (反应, 调控边, 缺口, 统计)。此函数不碰数据库，便于单测。"""
    vocab = read_vocabulary(raw)
    stats: dict[str, int] = defaultdict(int)
    reactions: dict[str, dict] = {}
    edges: dict[tuple, dict] = {}
    gaps: list[dict] = []

    def gap(row, reason, participant=None, drops=True):
        """drops=False：这一行仍然入库，只是其中某个参与者被丢掉。"""
        if drops:
            stats["rows_dropped"] += 1
        gaps.append(
            {
                "pathway_id": row["pathway_id"],
                "pathway_name": row["pathway_name"],
                "reason": reason,
                "detail": f"{row['From']} -> {row['To']}"[:400],
                "participant": participant,
            }
        )
        stats[f"gap_{reason}"] += 1

    def entities(name: str) -> tuple[list[tuple[str, str, str]], str | None]:
        """名称 → [(类型, 主键, 原名)]；无法确定时返回原因。"""
        out = []
        for part in _split(name) or [name]:
            pa = vocab["by_name"].get(part.lower())
            if pa is None:
                return [], "participant_without_identifier"
            if pa == "":
                return [], "participant_without_identifier"  # 同名多义，不选
            if key := vocab["inchikey"].get(pa):
                out.append(("compound", key, part))
            elif accession := vocab["uniprot"].get(pa):
                out.append(("protein", accession, part))
            else:
                return [], "participant_without_identifier"
        return out, None

    for row in read_pathways(raw):
        stats["rows"] += 1
        if row["in_progress"]:
            gap(row, "pathway_in_progress")
            continue
        word = row["Reaction Type"].strip()
        kind = KINDS.get(word)
        if kind is None and word not in REGULATION:
            gap(row, "kind_not_supported", word)
            continue
        pmids = [p.strip() for p in row["PMIDs"].split(",") if p.strip().isdigit()]
        if not pmids:
            gap(row, "no_evidence")
            continue
        if kind is None:
            _regulation(row, word, pmids, entities, edges, gap, stats)
            continue
        parts: list[tuple[str, str, str]] = []
        failed = False
        for side, role in (("From", "substrate"), ("To", "product")):
            found, why = entities(row[side])
            if why:
                gap(row, why, row[side][:200])
                failed = True
                break
            parts += [(role, *f) for f in found]
        if failed:
            continue
        enzyme_role = "transporter" if kind == "transport" else "enzyme"
        for symbol in _split(row["Controller"]):
            pa = vocab["by_name"].get(symbol.lower())
            accession = vocab["uniprot"].get(pa or "")
            if accession:
                parts.append((enzyme_role, "protein", accession, symbol))
            else:
                gap(row, "enzyme_not_in_uniprot", symbol, drops=False)
        organ, cl, raw_cell = organ_of_cell_type(raw, row["Cell Type"])
        reactions[record_id(row)] = {
            "source_record_id": record_id(row),
            "pathway_id": row["pathway_id"],
            "pathway_name": row["pathway_name"],
            "kind": kind,
            "class": reaction_class(row, kind),
            "organ_uberon": organ,
            "organ_basis": "cell_type_ontology" if organ else None,
            "cell_type_cl": cl,
            "cell_type_raw": raw_cell,
            "description": row.get("Summary") or None,
            "participants": parts,
            "pmids": pmids,
        }
        stats["rows_kept"] += 1
        stats["reactions"] = len(reactions)
        stats["with_organ"] += bool(organ)
    stats["pmids"] = sum(len(r["pmids"]) for r in reactions.values())
    return list(reactions.values()), list(edges.values()), gaps, dict(stats)


def _regulation(row, word, pmids, entities, edges, gap, stats) -> None:
    """「甲抑制乙」：写成一条 分子 → 蛋白 的边。两端类型不符的记入缺口。"""
    actor, _ = entities(row["From"])
    target, _ = entities(row["To"])
    if len(actor) != 1 or len(target) != 1:
        gap(row, "participant_without_identifier", f"{row['From']} / {row['To']}"[:200])
        return
    (atype, akey, aname), (ttype, taccession, tname) = actor[0], target[0]
    if atype != "compound" or ttype != "protein":
        gap(row, "kind_not_supported", f"{atype} -> {ttype}")
        return
    cls = reaction_class(row, "regulation")
    e = edges.setdefault(
        (akey, taccession, REGULATION[word], cls),
        {
            "inchikey": akey,
            "accession": taccession,
            "interaction": REGULATION[word],
            "class": cls,
            "pathway_id": row["pathway_id"],
            "pathway_name": row["pathway_name"],
            "description": row.get("Summary") or f"{aname} {word.lower()}s {tname}",
            "pmids": set(),
        },
    )
    e["pmids"] |= set(pmids)
    stats["rows_kept"] += 1
    stats["regulation_edges"] = len(edges)


def load_pathways(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    reactions, regulation, gaps, stats = build(raw)
    with conn.cursor() as cur:
        # 调控边与 ChEMBL 同表，只清除本来源写入的部分
        scope = "USING edge e WHERE x.edge_id = e.id AND e.snapshot_id = %s"
        cur.execute(f"DELETE FROM evidence x {scope} AND x.from_db = %s", (snapshot_id, SOURCE))
        cur.execute(
            f"DELETE FROM edge_source x {scope} AND x.source_db = %s", (snapshot_id, SOURCE)
        )
        cur.execute(
            """DELETE FROM edge e WHERE e.snapshot_id = %s AND NOT EXISTS
                 (SELECT 1 FROM edge_source s WHERE s.edge_id = e.id)""",
            (snapshot_id,),
        )
        # 只动本来源的分区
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

        wanted = {(t, p) for r in reactions for _, t, p, _ in r["participants"]}
        wanted |= {("compound", e["inchikey"]) for e in regulation}
        cur.execute(
            """INSERT INTO entity (snapshot_id, type, primary_id, name_en, source_db,
                                   source_record_id, tier)
               SELECT %s, 'compound', c.inchikey, coalesce(c.name_en, c.source_record_id),
                      c.source_db, c.source_record_id, 'A'
               FROM compound c WHERE c.snapshot_id = %s AND c.inchikey = ANY(%s)
               ON CONFLICT (snapshot_id, type, primary_id) DO NOTHING""",
            (snapshot_id, snapshot_id, [p for t, p in wanted if t == "compound"]),
        )
        cur.execute(
            "SELECT type::text, primary_id, id FROM entity WHERE snapshot_id = %s", (snapshot_id,)
        )
        ids = {(t, p): i for t, p, i in cur.fetchall()}

        kept = 0
        for r in sorted(reactions, key=lambda x: x["source_record_id"]):
            missing = [x for x in r["participants"] if (x[1], x[2]) not in ids]
            for _role, t, p, _ in missing:
                reason = (
                    "participant_not_in_snapshot" if t == "compound" else "enzyme_not_in_uniprot"
                )
                gaps.append(
                    {
                        "pathway_id": r["pathway_id"],
                        "pathway_name": r["pathway_name"],
                        "reason": reason,
                        "detail": r["description"],
                        "participant": p,
                    }
                )
                stats[f"db_gap_{reason}"] = stats.get(f"db_gap_{reason}", 0) + 1
            # 酶或转运体缺失只丢掉它自己；底物或产物缺失则整步无法成立
            r["participants"] = [x for x in r["participants"] if (x[1], x[2]) in ids]
            if any(x[0] in ("substrate", "product") for x in missing):
                stats["db_dropped"] = stats.get("db_dropped", 0) + 1
                continue
            rid = cur.execute(
                """INSERT INTO reaction (snapshot_id, source_db, source_record_id, pathway_id,
                     pathway_name, kind, class, organ_uberon, organ_basis, cell_type_cl,
                     cell_type_raw, tier, share_alike, no_sale, description)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'A', %s, %s, %s)
                   RETURNING id""",
                (
                    snapshot_id,
                    SOURCE,
                    r["source_record_id"],
                    r["pathway_id"],
                    r["pathway_name"],
                    r["kind"],
                    r["class"],
                    r["organ_uberon"],
                    r["organ_basis"],
                    r["cell_type_cl"],
                    r["cell_type_raw"],
                    LICENSE["share_alike"],
                    LICENSE["no_sale"],
                    r["description"],
                ),
            ).fetchone()[0]
            cur.executemany(
                "INSERT INTO reaction_participant VALUES (%s, %s, %s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                [
                    (rid, SOURCE, role, ids[t, p], name, None)
                    for role, t, p, name in r["participants"]
                ],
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
            kept += 1

        edges = 0
        for e in sorted(regulation, key=lambda x: (x["inchikey"], x["accession"], x["class"])):
            pair = (ids.get(("compound", e["inchikey"])), ids.get(("protein", e["accession"])))
            if None in pair:
                gaps.append(
                    {
                        "pathway_id": e["pathway_id"],
                        "pathway_name": e["pathway_name"],
                        "reason": "participant_not_in_snapshot",
                        "detail": e["description"],
                        "participant": e["inchikey"] if pair[0] is None else e["accession"],
                    }
                )
                continue
            # 边可能已由 ChEMBL 建立，此时累加来源与证据
            edge_id = cur.execute(
                """INSERT INTO edge (snapshot_id, source_entity, target_entity, interaction,
                                     class, tier)
                   VALUES (%s, %s, %s, %s, %s, 'A')
                   ON CONFLICT (snapshot_id, source_entity, target_entity, interaction, class)
                   DO UPDATE SET tier = 'A' RETURNING id""",
                (snapshot_id, *pair, e["interaction"], e["class"]),
            ).fetchone()[0]
            cur.execute(
                """INSERT INTO edge_source (edge_id, source_db, source_record_id, share_alike,
                     target_id, target_name, description)
                   VALUES (%s, %s, %s, true, %s, %s, %s)
                   ON CONFLICT (edge_id, source_db, source_record_id) DO NOTHING""",
                (edge_id, SOURCE, e["pathway_id"], e["pathway_id"], e["pathway_name"])
                + (e["description"],),
            )
            cur.executemany(
                """INSERT INTO evidence (edge_id, kind, ref_id, from_db, url)
                   VALUES (%s, 'pmid', %s, %s, %s)""",
                [
                    (edge_id, p, SOURCE, f"https://pubmed.ncbi.nlm.nih.gov/{p}/")
                    for p in sorted(e["pmids"])
                ],
            )
            edges += 1
        stats["regulation_edges_loaded"] = edges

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
    stats["loaded"] = kept
    stats["gaps"] = len(gaps)
    return dict(stats)
