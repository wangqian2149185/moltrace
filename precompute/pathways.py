"""M2 · P7：本快照里有反应的顶层通路，写成 web/assets/pathways.json。

界面用它做"灰底"：列出这些通路，当前分子出现过的点亮，其余灰显。
只列本快照确实有反应的通路，不列来源库里我们没收的部分，否则灰色会被当成"查过没有"。
"""

from __future__ import annotations

import json
from pathlib import Path

ASSET = Path(__file__).resolve().parents[1] / "web" / "assets" / "pathways.json"


def collect(conn, snapshot_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT r.pathway_path[1] AS top, r.source_db, count(DISTINCT r.id) AS reactions,
                  count(DISTINCT p.entity_id) FILTER (WHERE p.role IN ('substrate','product'))
           FROM reaction r
           LEFT JOIN reaction_participant p
             ON p.reaction_id = r.id AND p.source_db = r.source_db
           WHERE r.snapshot_id = %s AND r.pathway_path <> '{}'
           GROUP BY 1, 2 ORDER BY 3 DESC, 1""",
        (snapshot_id,),
    ).fetchall()
    return [
        {"name": top, "source_db": source, "reactions": n, "participants": members}
        for top, source, n, members in rows
    ]


def write_pathways(conn, snapshot_id: str, out: Path = ASSET) -> int:
    tops = collect(conn, snapshot_id)
    out.write_text(
        json.dumps(tops, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    return len(tops)
