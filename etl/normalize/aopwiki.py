"""M3 · P3/P4：AOP-Wiki 人类毒理级联 → tox_aop / tox_event / tox_relation。

三条硬性约束（DECISIONS.md 2026-12-17）：
1. 许可逐条 AOP 判断，`All rights reserved` 不入库
2. 物种必须显式过滤，只收本体编号指向人的 AOP；跨物种外推属 R1 禁止的预测
3. 分子只按来源库化学物节点自带的 InChIKey 对接，不按应激源名字匹配

证据：来源库的 `references` 是自由 HTML，八成条目抽不出 PMID/DOI。按 R3 以「数据库策展
记录 ID」为底，能抽到 PMID/DOI 的额外附上，不把正文里提到文献当作结构化文献。
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path

from lxml import etree

from etl.normalize.organs import organ_above

SOURCE = "aopwiki"
NS = "{http://www.aopkb.org/aop-xml}"
BASE = "https://aopwiki.org"

# 人类适用性：只认指向人的本体编号。NCBI 9606 与来源库的受控毒理物种表 WCS_9606
HUMAN_IDS = {"9606": "ncbi_taxon_9606", "WCS_9606": "curated_species_term"}
LEVELS = {"Molecular", "Cellular", "Tissue", "Organ", "Individual", "Population"}
ADJACENCY = {"adjacent", "non-adjacent"}
AOP_EVIDENCE = {"High", "Moderate", "Low", "Not Specified"}
# PR 的条目有两种：PR:<UniProt 登录号> 可直接对接，PR:000xxxxxx 要靠 PRO 本体，本快照没有
UNIPROT_IN_PR = re.compile(
    r"^PR:([OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})$"
)
PMID_IN_TEXT = re.compile(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|pubmed/|PMID[:\s]*)(\d{6,8})", re.I)
DOI_IN_TEXT = re.compile(r"10\.\d{4,9}/[^\s\"<>)\]]+")


def _text(el, tag: str) -> str:
    return (el.findtext(NS + tag) or "").strip()


def _refs(blob: str) -> tuple[list[str], list[str]]:
    """从自由文本里抽 PMID 与 DOI。抽不到就是抽不到，不猜、不补。"""
    pmids = sorted({p for p in PMID_IN_TEXT.findall(blob)})
    dois = sorted({d.rstrip(".,;") for d in DOI_IN_TEXT.findall(blob)})
    return pmids, dois


def parse(path: Path) -> dict:
    """一次扫完整份导出。文件解压后约 50 MB，直接读进来即可。"""
    with gzip.open(path, "rb") as fh:
        root = etree.parse(fh).getroot()
    vendor = root.find(NS + "vendor-specific")
    public = {
        el.get("id"): el.get("aop-wiki-id")
        for el in (vendor if vendor is not None else [])
        if el.get("id") and el.get("aop-wiki-id")
    }

    out: dict = {
        "version": (vendor.get("version", "").split()[0] if vendor is not None else ""),
        "public": public,
        "taxonomy": {},
        "chemical": {},
        "stressor": {},
        "object": {},
        "event": {},
        "relation": {},
        "aop": [],
    }
    for el in root.iter(NS + "taxonomy"):
        if el.get("id"):
            out["taxonomy"][el.get("id")] = {
                "name": _text(el, "name"),
                "source_id": _text(el, "source-id"),
            }
    for el in root.iter(NS + "chemical"):
        if el.get("id"):
            out["chemical"][el.get("id")] = {
                "inchikey": _text(el, "jchem-inchi-key") or _text(el, "indigo-inchi-key"),
                "name": _text(el, "preferred-name"),
            }
    for el in root.iter(NS + "stressor"):
        if el.get("id"):
            out["stressor"][el.get("id")] = {
                "name": _text(el, "name"),
                "chemicals": [c.get("chemical-id") for c in el.iter(NS + "chemical-initiator")],
            }
    for el in root.iter(NS + "biological-object"):
        if el.get("id"):
            out["object"][el.get("id")] = {
                "source": _text(el, "source"),
                "source_id": _text(el, "source-id"),
                "name": _text(el, "name"),
            }
    for el in root.iter(NS + "key-event"):
        if not el.get("id"):
            continue
        organ, cell = el.find(NS + "organ-term"), el.find(NS + "cell-term")
        pmids, dois = _refs(" ".join(el.itertext()))
        out["event"][el.get("id")] = {
            "title": _text(el, "title") or _text(el, "short-name"),
            "level": _text(el, "biological-organization-level"),
            "organ": _text(organ, "source-id") if organ is not None else "",
            "organ_source": _text(organ, "source") if organ is not None else "",
            "cell": _text(cell, "source-id") if cell is not None else "",
            "cell_source": _text(cell, "source") if cell is not None else "",
            "cell_name": _text(cell, "name") if cell is not None else "",
            "objects": [b.get("object-id") for b in el.iter(NS + "biological-event")],
            "taxonomy": [t.get("taxonomy-id") for t in el.iter(NS + "taxonomy")],
            "pmids": pmids,
            "dois": dois,
        }
    for el in root.iter(NS + "key-event-relationship"):
        if not el.get("id"):
            continue
        title = el.find(NS + "title")
        woe = el.find(NS + "weight-of-evidence")
        pmids, dois = _refs(" ".join(el.itertext()))
        out["relation"][el.get("id")] = {
            "upstream": _text(title, "upstream-id") if title is not None else "",
            "downstream": _text(title, "downstream-id") if title is not None else "",
            "note": (_text(woe, "value") if woe is not None else "") or None,
            "pmids": pmids,
            "dois": dois,
        }
    for el in root.iter(NS + "aop"):
        if not el.get("id"):
            continue
        status, mie = el.find(NS + "status"), el.find(NS + "molecular-initiating-event")
        ao = el.find(NS + "adverse-outcome")
        pmids, dois = _refs(" ".join(el.itertext()))
        out["aop"].append(
            {
                "uuid": el.get("id"),
                "title": _text(el, "title") or _text(el, "short-name"),
                "licence": _text(status, "wiki-license") if status is not None else "",
                "mie": mie.get("key-event-id") if mie is not None else None,
                "ao": ao.get("key-event-id") if ao is not None else None,
                "events": [k.get("key-event-id") for k in el.iter(NS + "key-event")],
                "relations": [
                    {
                        "id": r.get("id"),
                        "adjacency": _text(r, "adjacency"),
                        "evidence": _text(r, "evidence") or "Not Specified",
                    }
                    for r in el.iter(NS + "relationship")
                ],
                "stressors": [s.get("stressor-id") for s in el.iter(NS + "aop-stressor")],
                "taxonomy": [t.get("taxonomy-id") for t in el.iter(NS + "taxonomy")],
                "pmids": pmids,
                "dois": dois,
            }
        )
    return out


def human_basis(aop: dict, data: dict) -> str | None:
    """这条 AOP 凭什么算适用于人。AOP 本身或它的任一事件声明了人类即可，否则返回 None。

    只认本体编号。自由文本写着 human 的不算（见 tox_gap 的 species_free_text_only）。
    """
    found = set()
    terms = list(aop["taxonomy"])
    for key in aop["events"] + [aop["mie"], aop["ao"]]:
        if key:
            terms += data["event"].get(key, {}).get("taxonomy", [])
    for term in terms:
        source_id = data["taxonomy"].get(term, {}).get("source_id", "")
        if source_id in HUMAN_IDS:
            found.add(HUMAN_IDS[source_id])
    # NCBI 的编号更硬，有它就用它
    for basis in ("ncbi_taxon_9606", "curated_species_term"):
        if basis in found:
            return basis
    return None


def mentions_human(aop: dict, data: dict) -> bool:
    """只在自由文本里提到人，用于把这类 AOP 单独记一个缺口原因，而不是混在'非人类'里。"""
    terms = list(aop["taxonomy"])
    for key in aop["events"] + [aop["mie"], aop["ao"]]:
        if key:
            terms += data["event"].get(key, {}).get("taxonomy", [])
    return any("human" in data["taxonomy"].get(t, {}).get("name", "").lower() for t in terms)


def event_row(raw: Path, data: dict, key: str) -> dict | None:
    """一个事件的入库行。没有层级或没有标题的不入库（R4）。"""
    ev = data["event"].get(key)
    if not ev or ev["level"] not in LEVELS or not ev["title"]:
        return None
    organ = ev["organ"] if ev["organ_source"] == "UBERON" else None
    cell = ev["cell"] if ev["cell_source"] == "CL" else None
    display = organ_above(raw, organ) if organ else (organ_above(raw, cell) if cell else None)
    return {
        "source_record_id": data["public"].get(key, ""),
        "title": ev["title"],
        "level": ev["level"],
        "organ_uberon": organ,
        "organ_basis": ("source" if organ else None),
        "display_organ": display,
        "cell_type_cl": cell,
        "cell_type_raw": ev["cell_name"] or None,
        "objects": [
            data["object"][o]
            for o in ev["objects"]
            if o in data["object"] and UNIPROT_IN_PR.match(data["object"][o]["source_id"])
        ],
        "pmids": ev["pmids"],
        "dois": ev["dois"],
    }


def build(raw: Path, in_snapshot: set[str]) -> tuple[list[dict], list[dict], dict[str, int]]:
    """挑出能入库的 AOP，其余逐条记入缺口。`in_snapshot` 是本快照已有的 InChIKey 集合。

    一条 AOP 要全部满足才入库：许可允许、有人类本体编号、至少一个应激源的化学物在本快照里。
    """
    data = parse(raw / "aopwiki" / "aop-wiki.xml.gz")
    kept: list[dict] = []
    gaps: list[dict] = []
    stats: dict[str, int] = {"aops_upstream": len(data["aop"])}

    def gap(aop, reason, detail=None):
        """记一条缺口。不决定这条 AOP 去留，只是把来源库里对不上的东西留下来。"""
        gaps.append(
            {
                "aop_id": data["public"].get(aop["uuid"], ""),
                "aop_title": aop["title"],
                "reason": reason,
                "detail": detail,
            }
        )
        stats[f"gap_{reason}"] = stats.get(f"gap_{reason}", 0) + 1

    def drop(aop, reason, detail=None):
        """这条 AOP 不入库，原因只记一次，便于「入库 + 丢弃 = 来源总数」对得上。"""
        gap(aop, reason, detail)
        stats[f"dropped_{reason}"] = stats.get(f"dropped_{reason}", 0) + 1
        stats["aops_dropped"] = stats.get("aops_dropped", 0) + 1

    for aop in sorted(data["aop"], key=lambda a: int(data["public"].get(a["uuid"], "0") or 0)):
        if aop["licence"] not in ("BY-SA", "Open for adoption"):
            drop(aop, "licence_all_rights_reserved", aop["licence"])
            continue
        basis = human_basis(aop, data)
        if basis is None:
            reason = "species_free_text_only" if mentions_human(aop, data) else "species_not_human"
            drop(aop, reason)
            continue
        if not aop["stressors"]:
            drop(aop, "no_stressor")
            continue

        stressors, missing = [], []
        for sid in aop["stressors"]:
            st = data["stressor"].get(sid)
            if not st:
                continue
            if not st["chemicals"]:
                gap(aop, "stressor_without_chemical", st["name"])
                continue
            for cid in st["chemicals"]:
                chem = data["chemical"].get(cid)
                if not chem or not chem["inchikey"]:
                    gap(aop, "chemical_without_inchikey", (chem or {}).get("name") or cid)
                    continue
                if chem["inchikey"] not in in_snapshot:
                    missing.append(f"{chem['name']} ({chem['inchikey']})")
                    continue
                stressors.append(
                    {
                        "inchikey": chem["inchikey"],
                        "stressor_id": data["public"].get(sid, sid),
                        "stressor_name": st["name"],
                    }
                )
        if not stressors:
            for detail in sorted(set(missing))[1:20]:
                gap(aop, "chemical_not_in_snapshot", detail)
            if missing:
                drop(aop, "chemical_not_in_snapshot", sorted(set(missing))[0])
            else:
                drop(aop, "no_stressor")
            continue

        # 来源库的 key-events 列表并不完整：599 条里有 108 条的 KER 指向了没列进成员的事件
        # （AOP 260 的「蛋白加合物形成」连标题里都有）。KER 是这条 AOP 自己列的，它的两端
        # 就是这条级联的事件，按成员收进来，不算推断（DECISIONS.md 2026-12-17）。
        endpoints = []
        for rel in aop["relations"]:
            src = data["relation"].get(rel["id"])
            if src:
                endpoints += [src["upstream"], src["downstream"]]

        events, dangling = {}, False
        for key in dict.fromkeys(aop["events"] + [aop["mie"], aop["ao"]] + endpoints):
            if not key:
                continue
            row = event_row(raw, data, key)
            if row is None or not row["source_record_id"]:
                gap(aop, "event_without_level", (data["event"].get(key) or {}).get("title"))
                if key == aop["mie"]:
                    dangling = True
                continue
            row["roles"] = ["mie" if key == aop["mie"] else "ao" if key == aop["ao"] else "ke"]
            events[key] = row
        if dangling or aop["mie"] not in events:
            drop(aop, "relation_dangling", "molecular initiating event missing")
            continue

        relations = []
        for rel in aop["relations"]:
            src = data["relation"].get(rel["id"])
            if not src or src["upstream"] not in events or src["downstream"] not in events:
                gap(aop, "relation_dangling", rel["id"])
                continue
            if rel["adjacency"] not in ADJACENCY:
                gap(aop, "relation_dangling", f"adjacency={rel['adjacency']!r}")
                continue
            relations.append(
                {
                    "source_record_id": data["public"].get(rel["id"], rel["id"]),
                    "upstream": src["upstream"],
                    "downstream": src["downstream"],
                    "note": src["note"],
                    "pmids": src["pmids"],
                    "dois": src["dois"],
                    "adjacency": rel["adjacency"],
                    "evidence": (
                        rel["evidence"] if rel["evidence"] in AOP_EVIDENCE else "Not Specified"
                    ),
                }
            )

        kept.append(
            {
                "source_record_id": data["public"].get(aop["uuid"], ""),
                "title": aop["title"],
                "licence": aop["licence"],
                "human_basis": basis,
                "events": events,
                "relations": relations,
                "stressors": stressors,
                "pmids": aop["pmids"],
                "dois": aop["dois"],
            }
        )

    stats["aops_kept"] = len(kept)
    if stats["aops_kept"] + stats.get("aops_dropped", 0) != stats["aops_upstream"]:
        raise ValueError("every AOP must be either loaded or dropped with one reason")
    stats["events_kept"] = len({k for a in kept for k in a["events"]})
    stats["relations_kept"] = sum(len(a["relations"]) for a in kept)
    return kept, gaps, stats


def _evidence(cur, kind: str, oid: int, record: str, pmids: list[str], dois: list[str]) -> None:
    """R3 的下限：策展记录编号打底，抽得到的 PMID/DOI 额外附上。"""
    rows = [
        (
            "db_record",
            record,
            {
                "aop": f"{BASE}/aops/{record}",
                "event": f"{BASE}/events/{record}",
                "relation": f"{BASE}/relationships/{record}",
            }[kind],
        )
    ]
    rows += [("pmid", p, f"https://pubmed.ncbi.nlm.nih.gov/{p}/") for p in pmids]
    rows += [("doi", d, f"https://doi.org/{d}") for d in dois]
    cur.executemany(
        """INSERT INTO tox_evidence (source_db, object_kind, object_id, kind, ref_id, from_db, url)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
        [(SOURCE, kind, oid, k, r, SOURCE, u) for k, r, u in rows],
    )


def load_aopwiki(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    """把挑出来的 AOP 写进库。同一快照重跑先清空本来源的行，结果一致。"""
    with conn.cursor() as cur:
        in_snapshot = {
            r[0]
            for r in cur.execute(
                "SELECT inchikey FROM compound WHERE snapshot_id = %s", (snapshot_id,)
            ).fetchall()
        }
    kept, gaps, stats = build(raw, in_snapshot)

    with conn.cursor() as cur:
        for table in ("tox_aop_stressor", "tox_aop_relation", "tox_aop_member"):
            cur.execute(
                f"DELETE FROM {table} x USING tox_aop a"
                f" WHERE x.aop_id = a.id AND x.source_db = %s AND a.snapshot_id = %s",
                (SOURCE, snapshot_id),
            )
        cur.execute(
            "DELETE FROM tox_event_entity x USING tox_event e"
            " WHERE x.event_id = e.id AND x.source_db = %s AND e.snapshot_id = %s",
            (SOURCE, snapshot_id),
        )
        cur.execute(
            """DELETE FROM tox_evidence WHERE source_db = %s AND (
                 (object_kind = 'aop' AND object_id IN
                    (SELECT id FROM tox_aop WHERE snapshot_id = %s AND source_db = %s))
                 OR (object_kind = 'event' AND object_id IN
                    (SELECT id FROM tox_event WHERE snapshot_id = %s AND source_db = %s))
                 OR (object_kind = 'relation' AND object_id IN
                    (SELECT id FROM tox_relation WHERE snapshot_id = %s AND source_db = %s)))""",
            (SOURCE, snapshot_id, SOURCE, snapshot_id, SOURCE, snapshot_id, SOURCE),
        )
        for table in ("tox_relation", "tox_aop", "tox_event", "tox_gap"):
            cur.execute(
                f"DELETE FROM {table} WHERE source_db = %s AND snapshot_id = %s",
                (SOURCE, snapshot_id),
            )

        # 应激源命中的分子要有实体行，级联才挂得上去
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
                sorted({s["inchikey"] for a in kept for s in a["stressors"]}),
            ),
        )
        cur.execute(
            "SELECT type::text, primary_id, id FROM entity WHERE snapshot_id = %s", (snapshot_id,)
        )
        entity_ids = {(t, p): i for t, p, i in cur.fetchall()}

        # 事件在多条 AOP 之间共用，先按来源编号去重写一遍
        event_rows: dict[str, dict] = {}
        for aop in kept:
            for row in aop["events"].values():
                event_rows.setdefault(row["source_record_id"], row)
        event_ids: dict[str, int] = {}
        for record in sorted(event_rows, key=lambda r: int(r)):
            row = event_rows[record]
            eid = cur.execute(
                """INSERT INTO tox_event (snapshot_id, source_db, source_record_id, title, level,
                     organ_uberon, organ_basis, display_organ, cell_type_cl, cell_type_raw,
                     tier, share_alike, url)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'A', true, %s) RETURNING id""",
                (
                    snapshot_id,
                    SOURCE,
                    record,
                    row["title"],
                    row["level"],
                    row["organ_uberon"],
                    row["organ_basis"],
                    row["display_organ"],
                    row["cell_type_cl"],
                    row["cell_type_raw"],
                    f"{BASE}/events/{record}",
                ),
            ).fetchone()[0]
            event_ids[record] = eid
            _evidence(cur, "event", eid, record, row["pmids"], row["dois"])
            for obj in row["objects"]:
                key = ("protein", obj["source_id"].removeprefix("PR:"))
                if key in entity_ids:
                    cur.execute(
                        "INSERT INTO tox_event_entity VALUES (%s, %s, %s, 'object', %s)"
                        " ON CONFLICT DO NOTHING",
                        (eid, SOURCE, entity_ids[key], obj["source_id"]),
                    )
                    stats["objects_linked"] = stats.get("objects_linked", 0) + 1
                else:
                    gaps.append(
                        {
                            "aop_id": None,
                            "aop_title": row["title"],
                            "reason": "object_not_in_snapshot",
                            "detail": f"{obj['name']} ({obj['source_id']})"[:200],
                        }
                    )

        relation_ids: dict[str, int] = {}
        for aop in kept:
            for rel in aop["relations"]:
                record = rel["source_record_id"]
                if record in relation_ids:
                    continue
                up = event_ids[aop["events"][rel["upstream"]]["source_record_id"]]
                down = event_ids[aop["events"][rel["downstream"]]["source_record_id"]]
                rid = cur.execute(
                    """INSERT INTO tox_relation (snapshot_id, source_db, source_record_id,
                         upstream_event, downstream_event, tier, share_alike, note, url)
                       VALUES (%s, %s, %s, %s, %s, 'A', true, %s, %s) RETURNING id""",
                    (
                        snapshot_id,
                        SOURCE,
                        record,
                        up,
                        down,
                        rel["note"],
                        f"{BASE}/relationships/{record}",
                    ),
                ).fetchone()[0]
                relation_ids[record] = rid
                _evidence(cur, "relation", rid, record, rel["pmids"], rel["dois"])

        for aop in kept:
            record = aop["source_record_id"]
            aid = cur.execute(
                """INSERT INTO tox_aop (snapshot_id, source_db, source_record_id, title, licence,
                     human_basis, tier, share_alike, url)
                   VALUES (%s, %s, %s, %s, %s, %s, 'A', true, %s) RETURNING id""",
                (
                    snapshot_id,
                    SOURCE,
                    record,
                    aop["title"],
                    aop["licence"],
                    aop["human_basis"],
                    f"{BASE}/aops/{record}",
                ),
            ).fetchone()[0]
            _evidence(cur, "aop", aid, record, aop["pmids"], aop["dois"])
            cur.executemany(
                "INSERT INTO tox_aop_member VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [
                    (aid, SOURCE, event_ids[row["source_record_id"]], role)
                    for row in aop["events"].values()
                    for role in row["roles"]
                ],
            )
            cur.executemany(
                "INSERT INTO tox_aop_relation VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                [
                    (
                        aid,
                        SOURCE,
                        relation_ids[r["source_record_id"]],
                        r["adjacency"],
                        r["evidence"],
                    )
                    for r in aop["relations"]
                ],
            )
            cur.executemany(
                "INSERT INTO tox_aop_stressor VALUES (%s, %s, %s, %s, %s, 'inchikey')"
                " ON CONFLICT DO NOTHING",
                [
                    (
                        aid,
                        SOURCE,
                        entity_ids["compound", s["inchikey"]],
                        s["stressor_id"],
                        s["stressor_name"],
                    )
                    for s in aop["stressors"]
                    if ("compound", s["inchikey"]) in entity_ids
                ],
            )

        cur.executemany(
            """INSERT INTO tox_gap (snapshot_id, source_db, aop_id, aop_title, reason, detail)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            [
                (snapshot_id, SOURCE, g["aop_id"], g["aop_title"], g["reason"], g["detail"])
                for g in gaps
            ],
        )
    stats["gaps"] = len(gaps)
    return stats
