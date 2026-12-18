"""M3 · P6：B 级确定性遍历（CLAUDE.md §4）。

A 级是来源库的策展记录。B 级是沿这些记录走出来的：本分子经若干步反应生成某个产物，
而该产物有一条 A 级作用关系，于是得到一条「本分子的代谢产物作用于该靶点」。

三条要求，缺一不可：
- 规则写在 `traversal.toml`，不写进业务逻辑
- 每条 B 级边记下它的 A 级起点与每一步的反应 ID，可完整回溯
- 同一输入结果可复现：每一步都排序，不依赖字典或集合的顺序

B 级不得由 B 级再派生（`follow_tiers` 只有 A），否则会越传越远。
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

RULES_PATH = Path(__file__).with_name("traversal.toml")


@dataclass(frozen=True)
class Rules:
    max_hop: int
    follow_tiers: tuple[str, ...]
    cross_compartment: bool
    cross_organ: bool
    cofactors: dict[str, str]

    def as_json(self) -> dict:
        """写进 traversal_path 里，让每条 B 级边自带当时的规则。"""
        return {
            "max_hop": self.max_hop,
            "follow_tiers": list(self.follow_tiers),
            "cross_compartment": self.cross_compartment,
            "cross_organ": self.cross_organ,
            "cofactors": sorted(self.cofactors),
        }


def load_rules(path: Path = RULES_PATH) -> Rules:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    rules = Rules(
        max_hop=int(raw["max_hop"]),
        follow_tiers=tuple(raw["follow_tiers"]),
        cross_compartment=bool(raw["cross_compartment"]),
        cross_organ=bool(raw["cross_organ"]),
        cofactors=dict(raw.get("cofactors", {})),
    )
    if rules.max_hop < 1:
        raise ValueError("max_hop must be at least 1")
    if set(rules.follow_tiers) - {"A"}:
        raise ValueError("B 级只能由 A 级派生，follow_tiers 不得含其他级别")
    return rules


def read_steps(conn, snapshot_id: str, rules: Rules) -> list[dict]:
    """反应图的边：一步反应里的每个（底物，产物）对。排序固定，便于复现。"""
    rows = conn.execute(
        """SELECT r.id AS reaction_id, r.source_db, r.source_record_id, r.organ_uberon, r.cc_go,
                  se.primary_id AS src, pe.primary_id AS dst,
                  coalesce(se.name_en, '') AS src_name, coalesce(pe.name_en, '') AS dst_name
           FROM reaction r
           JOIN reaction_participant s
             ON s.reaction_id = r.id AND s.source_db = r.source_db AND s.role = 'substrate'
           JOIN entity se ON se.id = s.entity_id AND se.type = 'compound'
           JOIN reaction_participant p
             ON p.reaction_id = r.id AND p.source_db = r.source_db AND p.role = 'product'
           JOIN entity pe ON pe.id = p.entity_id AND pe.type = 'compound'
           WHERE r.snapshot_id = %s AND r.tier::text = ANY(%s) AND se.primary_id <> pe.primary_id
           ORDER BY se.primary_id, pe.primary_id, r.source_db, r.source_record_id""",
        (snapshot_id, list(rules.follow_tiers)),
    ).fetchall()
    keys = (
        "reaction_id",
        "source_db",
        "source_record_id",
        "organ_uberon",
        "cc_go",
        "src",
        "dst",
        "src_name",
        "dst_name",
    )
    return [dict(zip(keys, r, strict=True)) for r in rows]


def _compatible(path: list[dict], step: dict, rules: Rules) -> bool:
    """这一步能不能接在已有的链条后面。两边都写明了才比较，没写明的不算冲突。"""
    if not rules.cross_organ:
        organs = {s["organ_uberon"] for s in path if s["organ_uberon"]}
        if step["organ_uberon"] and organs and step["organ_uberon"] not in organs:
            return False
    if not rules.cross_compartment:
        for earlier in path:
            if not (earlier["cc_go"] and step["cc_go"]):
                continue
            if not set(earlier["cc_go"]) & set(step["cc_go"]):
                return False
    return True


def walk(steps: list[dict], start: str, rules: Rules) -> dict[str, list[dict]]:
    """从 start 出发的最短链条。返回 {产物: 这一条链的每一步}，不含 start 自己。

    同一产物有多条等长链时取反应记录号排序最小的那条，结果与输入顺序无关。
    """
    out_edges: dict[str, list[dict]] = {}
    for s in steps:
        # 辅因子不作为落脚点：从它继续往下走会把任意两个分子连起来
        if s["src"] in rules.cofactors or s["dst"] in rules.cofactors:
            continue
        out_edges.setdefault(s["src"], []).append(s)
    best: dict[str, list[dict]] = {}
    frontier: list[tuple[str, list[dict]]] = [(start, [])]
    for _hop in range(rules.max_hop):
        nxt: dict[str, list[dict]] = {}
        for node, path in frontier:
            for step in out_edges.get(node, []):
                dst = step["dst"]
                if dst == start or dst in best or not _compatible(path, step, rules):
                    continue
                candidate = [*path, step]
                key = [(x["source_db"], x["source_record_id"]) for x in candidate]
                if dst not in nxt or key < [
                    (x["source_db"], x["source_record_id"]) for x in nxt[dst]
                ]:
                    nxt[dst] = candidate
        if not nxt:
            break
        best.update(nxt)
        frontier = sorted(nxt.items())
    return best


def derive(conn, snapshot_id: str, rules: Rules) -> tuple[list[dict], dict[str, int]]:
    """走出所有 B 级边。已经有同样的 A 级边时不重复生成。"""
    steps = read_steps(conn, snapshot_id, rules)
    a_edges = conn.execute(
        """SELECT e.id, c.primary_id, p.primary_id, p.id, e.interaction, e.class::text
           FROM edge e
           JOIN entity c ON c.id = e.source_entity AND c.type = 'compound'
           JOIN entity p ON p.id = e.target_entity
           WHERE e.snapshot_id = %s AND e.tier = 'A'
           ORDER BY c.primary_id, p.primary_id, e.interaction, e.class""",
        (snapshot_id,),
    ).fetchall()
    by_compound: dict[str, list[tuple]] = {}
    existing: set[tuple[str, str, str, str]] = set()
    for row in a_edges:
        by_compound.setdefault(row[1], []).append(row)
        existing.add((row[1], row[2], row[4], row[5]))

    entity_ids = dict(
        conn.execute(
            "SELECT primary_id, id FROM entity WHERE snapshot_id = %s AND type = 'compound'",
            (snapshot_id,),
        ).fetchall()
    )
    starts = sorted({s["src"] for s in steps} & set(entity_ids))
    stats = {
        "steps": len(steps),
        "starting_molecules": len(starts),
        "already_a_level": 0,
        "max_hop": rules.max_hop,
    }
    found: dict[tuple[str, str, str, str], dict] = {}
    for start in starts:
        for product, path in sorted(walk(steps, start, rules).items()):
            for edge_id, _c, target, target_entity, interaction, cls in by_compound.get(
                product, []
            ):
                key = (start, target, interaction, cls)
                if key in existing:
                    stats["already_a_level"] += 1
                    continue
                # 同一结论有几条链时留最短的，等长时留已选的那条，结果与遍历顺序无关
                if key in found and len(found[key]["path"]) <= len(path):
                    continue
                found[key] = {
                    "start": start,
                    "start_entity": entity_ids[start],
                    "target": target,
                    "target_entity": target_entity,
                    "interaction": interaction,
                    "class": cls,
                    "from_edge": edge_id,
                    "via": product,
                    "path": path,
                }
    stats["edges"] = len(found)
    stats["hop_1"] = sum(1 for v in found.values() if len(v["path"]) == 1)
    return [found[k] for k in sorted(found)], stats


def load_traversal(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    """把 B 级边写进库。先删掉本快照所有 B 级边，重跑结果一致。

    `raw` 用不上：遍历只用库里已有的 A 级记录，不读原始文件。
    """
    rules = load_rules()
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM edge WHERE snapshot_id = %s AND tier = 'B'",
            (snapshot_id,),
        )
        edges, stats = derive(cur, snapshot_id, rules)
        for e in edges:
            path = {
                "rules": rules.as_json(),
                "start": {"inchikey": e["start"]},
                "steps": [
                    {
                        "reaction": s["source_record_id"],
                        "source_db": s["source_db"],
                        "from": s["src"],
                        "from_name": s["src_name"],
                        "to": s["dst"],
                        "to_name": s["dst_name"],
                        "organ": s["organ_uberon"],
                    }
                    for s in e["path"]
                ],
                # 最后一步不是反应，是终点产物自己的那条 A 级作用关系。
                # 这里只记它的稳定身份（分子、靶点、作用类型），不记数据库自增号：
                # 自增号在不同库里不一样，写进切片会让同一份快照在两个库里产出不同的文件。
                "a_edge": {
                    "compound": e["via"],
                    "target": e["target"],
                    "interaction": e["interaction"],
                },
            }
            new_id = cur.execute(
                """INSERT INTO edge (snapshot_id, source_entity, target_entity, interaction, class,
                     tier, derived_from, hop_count, traversal_path)
                   VALUES (%s, %s, %s, %s, %s, 'B', %s, %s, %s) RETURNING id""",
                (
                    snapshot_id,
                    e["start_entity"],
                    e["target_entity"],
                    e["interaction"],
                    e["class"],
                    e["from_edge"],
                    len(e["path"]),
                    json.dumps(path, ensure_ascii=False),
                ),
            ).fetchone()[0]
            # 来源与证据都照抄起点那条 A 级边，再加上路上每一步反应的记录与文献
            cur.execute(
                """INSERT INTO edge_source
                     (edge_id, source_db, source_record_id, share_alike, target_id, target_name,
                      target_type, target_members, molecule_record_id, description, comment,
                      variant, direct_interaction)
                   SELECT %s, s.source_db, s.source_record_id, s.share_alike, s.target_id,
                          s.target_name, s.target_type, s.target_members, s.molecule_record_id,
                          s.description, s.comment, s.variant, s.direct_interaction
                   FROM edge_source s WHERE s.edge_id = %s ON CONFLICT DO NOTHING""",
                (new_id, e["from_edge"]),
            )
            cur.executemany(
                """INSERT INTO edge_source
                     (edge_id, source_db, source_record_id, share_alike, description)
                   SELECT %s, r.source_db, r.source_record_id, r.share_alike, r.description
                   FROM reaction r WHERE r.id = %s ON CONFLICT DO NOTHING""",
                [(new_id, s["reaction_id"]) for s in e["path"]],
            )
            cur.execute(
                """INSERT INTO evidence (edge_id, kind, ref_id, citation, from_db)
                   SELECT %s, v.kind, v.ref_id, v.citation, v.from_db
                   FROM evidence v WHERE v.edge_id = %s""",
                (new_id, e["from_edge"]),
            )
            cur.executemany(
                """INSERT INTO evidence (edge_id, kind, ref_id, from_db)
                   SELECT %s, v.kind, v.ref_id, v.from_db
                   FROM reaction_evidence v WHERE v.reaction_id = %s AND v.source_db = %s""",
                [(new_id, s["reaction_id"], s["source_db"]) for s in e["path"]],
            )
    return stats
