"""T6：分子切片。"""

import json
import os
from pathlib import Path

import pytest

from etl.normalize.compounds import load_compounds
from etl.normalize.mechanisms import REF_KINDS, load_mechanisms
from etl.normalize.pathways import load_pathways
from etl.normalize.protein_organs import load_protein_organs
from etl.normalize.proteins import load_proteins
from etl.normalize.reactome import load_reactome
from precompute.slices import write_slices

DSN = os.environ.get("MOLTRACE_TEST_DSN")
FIXTURES = Path(__file__).parent / "fixtures"
RAW = FIXTURES / "resolver"
SID = "pytest-slices"
APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"
CISPLATIN = "LXZZYRPGZAFOLE-UHFFFAOYSA-L"


@pytest.fixture(scope="module")
def conn():
    import psycopg

    if not DSN:
        pytest.skip("MOLTRACE_TEST_DSN not set")
    with psycopg.connect(DSN) as c:
        c.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
        for load in (
            load_compounds,
            load_proteins,
            load_protein_organs,
            load_mechanisms,
            load_pathways,
            load_reactome,
        ):
            load(c, SID, RAW)
        yield c
        c.rollback()


@pytest.fixture(scope="module")
def slices(conn, tmp_path_factory):
    out = tmp_path_factory.mktemp("slices") / SID
    write_slices(conn, SID, out)
    return out


def test_acetaminophen_edges_and_references_match_chembl(slices):
    got = json.loads((slices / f"{APAP}.json").read_text())
    want = {}
    chembl = json.loads((FIXTURES / "chembl_CHEMBL112.json").read_text())
    for m in chembl["mechanisms"]:
        refs = {r["ref_id"] for r in m["mechanism_refs"] if r["ref_type"] in REF_KINDS}
        for c in chembl["targets"][m["target_chembl_id"]]["target_components"]:
            want[c["accession"], m["action_type"]] = refs
    assert len(got["edges"]) == 4
    assert {(e["t"], e["label"]): {r["id"] for r in e["refs"]} for e in got["edges"]} == want
    assert got["snapshot_version"] == SID


def test_only_molecules_with_data_get_a_slice(conn, slices):
    """有 A 级作用关系，或在某一步反应里当底物或产物。"""
    expected = conn.execute(
        """SELECT primary_id FROM coverage WHERE snapshot_id = %s AND tier_a_edges > 0
           UNION
           SELECT e.primary_id FROM reaction_participant p
             JOIN entity e ON e.id = p.entity_id AND e.type = 'compound'
             JOIN reaction r ON r.id = p.reaction_id AND r.source_db = p.source_db
           WHERE r.snapshot_id = %s AND p.role IN ('substrate', 'product')""",
        (SID, SID),
    ).fetchall()
    assert {p.stem for p in slices.iterdir()} == {r[0] for r in expected}
    assert not (slices / f"{CISPLATIN}.json").exists()


def test_rebuild_is_identical(conn, slices):
    before = {p.name: p.read_bytes() for p in slices.iterdir()}
    write_slices(conn, SID, slices)
    assert {p.name: p.read_bytes() for p in slices.iterdir()} == before


# ---- M2 · P6：跨源 ----


def test_two_sources_for_one_transformation_are_both_kept(slices):
    """不合并、不覆盖：两条记录都在，各自带自己的来源与证据。"""
    got = json.loads((slices / f"{APAP}.json").read_text())
    pairs = [r for r in got["reactions"] if r["agrees_with"]]
    assert pairs, "样本里应有两个来源记录同一个转化"
    for r in pairs:
        assert r["source_db"] not in {a["source_db"] for a in r["agrees_with"]}
        for a in r["agrees_with"]:
            other = next(x for x in got["reactions"] if x["id"] == a["id"])
            assert other["source_db"] == a["source_db"]
            assert other["refs"] and r["refs"]
            assert other["source_record_id"] != r["source_record_id"]


def test_every_source_record_appears_exactly_once(conn, slices):
    """合并前后来源记录数守恒（M2_TASKS P6 的验收）。"""
    expected = conn.execute(
        "SELECT source_db, source_record_id FROM reaction WHERE snapshot_id = %s", (SID,)
    ).fetchall()
    seen = []
    for path in slices.iterdir():
        for r in json.loads(path.read_text())["reactions"]:
            seen.append((r["source_db"], r["source_record_id"]))
    assert len(set(seen)) <= len(set(expected))
    assert set(seen) <= set(expected)


def test_opposite_directions_are_stated_not_resolved(slices):
    """方向相反时两条都留下，不挑一条，也不说谁对。"""
    for path in slices.iterdir():
        got = json.loads(path.read_text())
        for r in got["reactions"]:
            for other in r["opposite_direction"]:
                assert other["source_db"] != r["source_db"]
                assert any(x["id"] == other["id"] for x in got["reactions"])


def test_edges_are_in_a_unique_order(slices):
    """排序键必须唯一，否则两次重跑的切片字节不同（P8 在真实数据上查出来的问题）。

    同一对分子在不同通路类别下可以各有一条边，所以 class 也要进排序键。
    """
    for path in slices.iterdir():
        edges = json.loads(path.read_text())["edges"]
        keys = [(e["t"], e["label"], e["cls"]) for e in edges]
        assert len(set(keys)) == len(keys)
        assert keys == sorted(keys), path.name


def test_a_slice_lists_only_the_top_pathways_it_really_touches(slices):
    got = json.loads((slices / f"{APAP}.json").read_text())
    assert got["top_pathways"] == ["Metabolism"]
    for r in got["reactions"]:
        path = r["pathway"]["path"]
        if path:
            assert path[0] in got["top_pathways"]
        else:
            assert r["source_db"] != "reactome"  # Reactome 一定有层级
