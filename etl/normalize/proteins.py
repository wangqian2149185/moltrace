"""T4：UniProt 人类 reviewed 条目 → 蛋白实体、亚细胞定位、PDB 编号。

定位按 UniProt 自己给出的证据代码分类。依据同源蛋白写成的注释予以保留，
但与直接证据分开（见 DECISIONS.md）。
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path

from psycopg.types.json import Jsonb

SUBCELL = Path(__file__).parents[1] / "reference" / "uniprot_subcell.tsv"

# 一条注释有多个证据代码时，取排在最前的依据
BASIS = (
    ("ECO:0000269", "direct"),
    ("ECO:0000303", "direct"),
    ("ECO:0000250", "by_similarity"),
    ("ECO:0000305", "curator_inference"),
    ("ECO:0000255", "sequence_model"),
)


def read_subcell(release: str) -> dict[str, list[str]]:
    """{SL ID: [GO ID]}。对照表版本必须与快照的 UniProt 版本一致。"""
    head, *rows = SUBCELL.read_text(encoding="utf-8").splitlines()
    if f"\trelease={release}\t" not in head:
        raise ValueError(f"{SUBCELL.name} does not match UniProt {release}; regenerate it")
    fields = (r.split("\t") for r in rows)
    return {sl: go.split("|") if go else [] for sl, _, go in fields}


def basis(evidences: list[dict]) -> str:
    codes = {e["evidenceCode"] for e in evidences}
    if not codes:
        return "unspecified"
    if unknown := codes - {c for c, _ in BASIS}:
        raise ValueError(f"unclassified evidence codes: {sorted(unknown)}")
    return next(b for c, b in BASIS if c in codes)


def _evidence(evidences: list[dict]) -> Jsonb:
    return Jsonb(
        [
            {"code": e["evidenceCode"], "source": e.get("source"), "id": e.get("id")}
            for e in evidences
        ]
    )


def locations(entry: dict, sl2go: dict[str, list[str]]) -> list[tuple]:
    """protein_location 的各列（不含 entity_id）。"""
    out = []
    for c in entry.get("comments", []):
        if c["commentType"] != "SUBCELLULAR LOCATION":
            continue
        molecule = c.get("molecule")
        for s in c.get("subcellularLocations", []):
            loc, ev = s["location"], s["location"].get("evidences", [])
            out.append(
                (loc["id"], loc["value"], sl2go[loc["id"]])
                + (s.get("topology", {}).get("value"), s.get("orientation", {}).get("value"))
                + (molecule, None, basis(ev), _evidence(ev))
            )
        for t in c.get("note", {}).get("texts", []):
            ev = t.get("evidences", [])
            out.append(
                (None, None, None, None, None, molecule, t["value"], basis(ev), _evidence(ev))
            )
    return out


def entity(entry: dict, locs: list[tuple]) -> dict:
    refs: dict[str, list[dict]] = {}
    for x in entry.get("uniProtKBCrossReferences", []):
        refs.setdefault(x["database"], []).append(x)
    xrefs: dict = {"uniprot_id": entry["uniProtkbId"]}
    if symbol := (entry.get("genes") or [{}])[0].get("geneName", {}).get("value"):
        xrefs["gene_symbol"] = symbol
    if hgnc := sorted(x["id"] for x in refs.get("HGNC", [])):
        xrefs["hgnc"] = hgnc
    genes = {
        p["value"].split(".")[0]
        for x in refs.get("Ensembl", [])
        for p in x["properties"]
        if p["key"] == "GeneId"
    }
    if genes:
        xrefs["ensembl_gene"] = sorted(genes)
    return {
        "name": entry["proteinDescription"]["recommendedName"]["fullName"]["value"],
        "xrefs": xrefs,
        "cc_go": sorted({g for loc in locs if loc[7] == "direct" for g in loc[2] or []}),
        "pdb_ids": sorted(x["id"] for x in refs.get("PDB", [])),  # [] = 明确没有结构
    }


def load_proteins(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    d = raw / "uniprot"
    sl2go = read_subcell(json.loads((d / "manifest.json").read_text())["version"])
    stats: Counter = Counter()
    rows, locs = [], {}
    with gzip.open(d / "human_reviewed.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            entry = json.loads(line)
            accession = entry["primaryAccession"]
            locs[accession] = locations(entry, sl2go)
            e = entity(entry, locs[accession])
            rows.append(
                (snapshot_id, accession, e["name"], Jsonb(e["xrefs"]), e["cc_go"], e["pdb_ids"])
                + (accession,)
            )
            stats["proteins"] += 1
            stats["without_structure"] += not e["pdb_ids"]
            kinds = {x[7] for x in locs[accession] if x[0]}
            stats["without_location"] += not kinds
            stats["with_direct_location"] += "direct" in kinds
            stats["only_by_similarity"] += kinds == {"by_similarity"}
            for x in locs[accession]:
                stats[f"{'locations' if x[0] else 'notes'}_{x[7]}"] += 1
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO entity (snapshot_id, type, primary_id, name_en, xrefs, cc_go, pdb_ids,
                                   source_db, source_record_id, tier)
               VALUES (%s, 'protein', %s, %s, %s, %s, %s, 'uniprot', %s, 'A')
               ON CONFLICT (snapshot_id, type, primary_id) DO UPDATE SET
                 name_en = excluded.name_en, xrefs = excluded.xrefs, cc_go = excluded.cc_go,
                 pdb_ids = excluded.pdb_ids""",
            rows,
        )
        cur.execute(
            "SELECT primary_id, id FROM entity WHERE snapshot_id = %s AND type = 'protein'",
            (snapshot_id,),
        )
        ids = dict(cur.fetchall())
        cur.execute(
            """DELETE FROM protein_location l USING entity e
               WHERE l.entity_id = e.id AND e.snapshot_id = %s""",
            (snapshot_id,),
        )
        with cur.copy(
            """COPY protein_location (entity_id, sl_id, name, cc_go, topology, orientation,
                 molecule, note, basis, evidence) FROM STDIN"""
        ) as copy:
            for accession, items in locs.items():
                for item in items:
                    copy.write_row((ids[accession], *item))
    return dict(stats)
