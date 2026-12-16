"""T5：人工整理的蛋白 → 器官小表（curation/protein_organs.tsv），C 级。"""

from __future__ import annotations

import csv
import re
from pathlib import Path

TABLE = Path(__file__).parents[2] / "curation" / "protein_organs.tsv"


def read_rows(path: Path = TABLE) -> list[dict]:
    lines = [x for x in path.read_text(encoding="utf-8").splitlines() if not x.startswith("#")]
    rows = list(csv.DictReader(lines, delimiter="\t"))
    for r in rows:
        r["pmids"] = r["pmids"].split("|")
        if not all(re.fullmatch(r"\d+", p) for p in r["pmids"]) or not r["reviewed_on"]:
            raise ValueError(f"protein_organs: every row needs PMIDs and a review date: {r}")
    return rows


def load_protein_organs(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    rows = read_rows()
    conn.execute(
        """DELETE FROM protein_organ o USING entity e
           WHERE o.entity_id = e.id AND e.snapshot_id = %s""",
        (snapshot_id,),
    )
    for r in rows:
        found = conn.execute(
            """INSERT INTO protein_organ (entity_id, organ_uberon, pmids, source_record_id,
                                          reviewed_on)
               SELECT id, %s, %s, %s, %s FROM entity
               WHERE snapshot_id = %s AND type = 'protein' AND primary_id = %s""",
            (r["organ_uberon"], r["pmids"], f"{r['accession']}/{r['organ_uberon']}")
            + (r["reviewed_on"], snapshot_id, r["accession"]),
        ).rowcount
        if found != 1:
            raise ValueError(f"protein_organs: {r['accession']} is not in the snapshot")
    return {"rows": len(rows), "proteins": len({r["accession"] for r in rows})}
