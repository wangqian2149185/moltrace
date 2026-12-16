"""T2：raw → compound / unkeyed_molecule / synonym。

只做确定性关联，不做任何模糊匹配：
- InChIKey 取 ChEMBL standard_inchi_key；小分子缺失时才用 Wikidata 补，条件见 wikidata_fills()
- 母体取 ChEMBL molecule_hierarchy，不按名称或骨架推断
- PubChem CID 取 UniChem 映射
- Wikidata 名称按 ChEMBL ID 关联，且要求两边 InChIKey 一致。不能只按 InChIKey 关联：
  顺铂与反铂的标准 InChIKey 完全相同
"""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from resolver.terms import is_valid_cas, normalize


def read_table(path: Path) -> Iterator[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        cols = json.loads(next(f))
        for line in f:
            yield dict(zip(cols, json.loads(line), strict=True))


def wikidata_fills(
    unkeyed: dict[str, str | None], polymers: set[str], wd_keys: dict[str, set[str]], used: set[str]
) -> dict[str, str]:
    """{chembl_id: inchikey}。只补小分子、非聚合物，且键唯一、不与任何其他分子冲突。"""
    claims: dict[str, list[str]] = defaultdict(list)
    for chembl, mtype in unkeyed.items():
        keys = wd_keys.get(chembl, set())
        if mtype == "Small molecule" and chembl not in polymers and len(keys) == 1:
            claims[next(iter(keys))].append(chembl)
    return {c[0]: k for k, c in claims.items() if len(c) == 1 and k not in used}


TABLES = ["synonym", "compound", "unkeyed_molecule"]


@contextmanager
def rebuilt_indexes(cur, tables: list[str]):
    """事务内撤掉二级索引与唯一/外键约束，批量写入后一次性重建（重建时全量校验）。

    千万级随机索引插入在小 shared_buffers 下几乎全是磁盘随机读，实测慢两个数量级。
    """
    cur.execute("SET LOCAL maintenance_work_mem = '1GB'")
    cur.execute(
        """SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint
           WHERE conrelid = ANY(%s::regclass[]) AND contype IN ('u', 'f') ORDER BY contype DESC""",
        (tables,),
    )
    constraints = cur.fetchall()
    cur.execute(
        """SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid) FROM pg_index i
           WHERE i.indrelid = ANY(%s::regclass[]) AND NOT EXISTS
             (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid)""",
        (tables,),
    )
    indexes = cur.fetchall()
    for table, name, _ in constraints:
        cur.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
    for name, _ in indexes:
        cur.execute(f"DROP INDEX {name}")
    yield
    for table, name, definition in constraints:
        cur.execute(f'ALTER TABLE {table} ADD CONSTRAINT "{name}" {definition}')
    for _, definition in indexes:
        cur.execute(definition)


def load_compounds(conn, snapshot_id: str, raw: Path) -> dict[str, int]:
    """在一个事务内重建该快照的解析层数据；重跑结果一致。"""
    chembl = raw / "chembl"
    structures = {
        r["molregno"]: (r["standard_inchi_key"], r["canonical_smiles"])
        for r in read_table(chembl / "compound_structures.jsonl.gz")
    }
    molecules = {}
    polymers = set()
    for r in read_table(chembl / "molecule_dictionary.jsonl.gz"):
        molecules[r["molregno"]] = (r["chembl_id"], r["pref_name"], r["molecule_type"])
        if r["polymer_flag"] == "1":
            polymers.add(r["chembl_id"])

    wd_keys: dict[str, set[str]] = defaultdict(set)
    item_ids: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in read_table(raw / "wikidata" / "ids.jsonl.gz"):
        wd_keys[r["chembl"]].add(r["inchikey"])
        item_ids[r["item"]].append((r["chembl"], r["inchikey"]))
    unkeyed = {c: t for m, (c, _, t) in molecules.items() if m not in structures}
    fills = wikidata_fills(unkeyed, polymers, wd_keys, {k for k, _ in structures.values()})

    key_of = {m: k for m, (k, _) in structures.items()}
    key_of |= {m: fills[c] for m, (c, _, _) in molecules.items() if c in fills}
    parent = {
        r["molregno"]: key_of.get(r["parent_molregno"])
        for r in read_table(chembl / "molecule_hierarchy.jsonl.gz")
    }
    cids: dict[str, list[str]] = defaultdict(list)
    with gzip.open(raw / "unichem" / "src1src22.txt.gz", "rt") as f:
        next(f)
        for line in f:
            c, cid = line.split()
            cids[c].append(cid)

    stats: dict[str, int] = defaultdict(int)
    with conn.cursor() as cur, rebuilt_indexes(cur, TABLES):
        for table, column in (("compound", "compound_id"), ("unkeyed_molecule", "unkeyed_id")):
            cur.execute(
                f"DELETE FROM synonym s USING {table} t"
                f" WHERE s.{column} = t.id AND t.snapshot_id = %s",
                (snapshot_id,),
            )
            cur.execute(f"DELETE FROM {table} WHERE snapshot_id = %s", (snapshot_id,))
        with cur.copy(
            "COPY compound (snapshot_id, inchikey, inchikey_source, parent_inchikey, name_en,"
            " smiles, pubchem_cids, source_db, source_record_id, tier) FROM STDIN"
        ) as copy:
            for m, (c, name, _) in molecules.items():
                if m in key_of:
                    source = "chembl" if m in structures else "wikidata"
                    smiles = structures[m][1] if m in structures else None
                    ids = sorted(cids.get(c, ()), key=int)
                    copy.write_row(
                        (snapshot_id, key_of[m], source, parent.get(m), name, smiles, ids)
                        + ("chembl", c, "A")
                    )
                    stats["compounds"] += 1
                    stats["inchikey_from_wikidata"] += source == "wikidata"
        with cur.copy(
            "COPY unkeyed_molecule (snapshot_id, name_en, molecule_type, source_db,"
            " source_record_id) FROM STDIN"
        ) as copy:
            for m, (c, name, mtype) in molecules.items():
                if m not in key_of:
                    copy.write_row((snapshot_id, name, mtype, "chembl", c))
                    stats["unkeyed"] += 1

        cur.execute(
            "SELECT source_record_id, id FROM compound WHERE snapshot_id = %s", (snapshot_id,)
        )
        keyed_row = dict(cur.fetchall())
        cur.execute(
            "SELECT source_record_id, id FROM unkeyed_molecule WHERE snapshot_id = %s",
            (snapshot_id,),
        )
        unkeyed_row = dict(cur.fetchall())

        with cur.copy(
            "COPY synonym (compound_id, unkeyed_id, term_norm, term_raw, source_db, is_cas)"
            " FROM STDIN"
        ) as copy:
            for source, pairs in (
                ("chembl", _chembl_terms(chembl, molecules)),
                ("wikidata", _wikidata_terms(raw / "wikidata", item_ids, molecules, key_of)),
                ("pubchem", _pubchem_terms(raw / "pubchem", cids)),
            ):
                for chembl_id, term in pairs:
                    if not (norm := normalize(term)):
                        stats["terms_without_searchable_text"] += 1
                        continue
                    row = keyed_row.get(chembl_id)
                    other = None if row else unkeyed_row[chembl_id]
                    copy.write_row((row, other, norm, term, source, is_valid_cas(term)))
                    stats[f"synonyms_{source}"] += 1
    conn.execute("ANALYZE compound, synonym")
    return dict(stats)


def _chembl_terms(d: Path, molecules: dict) -> Iterator[tuple[str, str]]:
    seen = set()
    for c, name, _ in molecules.values():
        if name:
            seen.add((c, name))
    for r in read_table(d / "molecule_synonyms.jsonl.gz"):
        seen.add((molecules[r["molregno"]][0], r["synonyms"]))
    yield from sorted(seen)


def _wikidata_terms(
    d: Path, item_ids: dict, molecules: dict, key_of: dict
) -> Iterator[tuple[str, str]]:
    ours = {c: key_of.get(m) for m, (c, _, _) in molecules.items()}
    seen = set()
    for table, field in (("names_zh", "name"), ("cas", "cas")):
        for r in read_table(d / f"{table}.jsonl.gz"):
            for chembl, key in item_ids[r["item"]]:
                if key and ours.get(chembl) == key:
                    seen.add((chembl, r[field]))
    yield from sorted(seen)


def _pubchem_terms(d: Path, cids: dict[str, list[str]]) -> Iterator[tuple[str, str]]:
    by_cid: dict[str, list[str]] = defaultdict(list)
    for c, ids in cids.items():
        for cid in ids:
            by_cid[cid].append(c)
    path = d / "CID-Synonym-filtered.chembl-subset.gz"
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
        for line in f:
            cid, term = line.rstrip("\n").split("\t", 1)
            for c in by_cid[cid]:
                yield c, term
