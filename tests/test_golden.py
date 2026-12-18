"""T8：黄金集存档、比对与覆盖率。"""

import json
import os
from pathlib import Path

import pytest

from etl.merge.traverse import load_traversal
from etl.normalize.aopwiki import load_aopwiki
from etl.normalize.compounds import load_compounds
from etl.normalize.mechanisms import load_mechanisms
from etl.normalize.pathways import load_pathways
from etl.normalize.protein_organs import load_protein_organs
from etl.normalize.proteins import load_proteins
from etl.normalize.reactome import load_reactome
from precompute.golden import GOLDEN, GOLDEN_DIR, accept, compare, coverage, report
from precompute.slices import write_slices

DSN = os.environ.get("MOLTRACE_TEST_DSN")
RAW = Path(__file__).parent / "fixtures" / "resolver"
SID = "pytest-golden"


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    import psycopg

    if not DSN:
        pytest.skip("MOLTRACE_TEST_DSN not set")
    out = tmp_path_factory.mktemp("slices")
    with psycopg.connect(DSN) as conn:
        conn.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
        for load in (
            load_compounds,
            load_proteins,
            load_protein_organs,
            load_mechanisms,
            load_pathways,
            load_reactome,
            load_aopwiki,
            load_traversal,
        ):
            load(conn, SID, RAW)
        write_slices(conn, SID, out / SID)
        yield conn, out
        conn.rollback()


def test_fixture_reproduces_the_golden_files(db):
    """样本取自真实快照，所以 8 个分子的输出须与完整快照的存档逐字相同。"""
    conn, out = db
    assert compare(conn, SID, out) == {}


def test_a_change_is_reported_until_accepted(db, tmp_path):
    conn, out = db
    assert set(compare(conn, SID, out, tmp_path)) == set(GOLDEN)
    accept(conn, SID, out, tmp_path)
    assert compare(conn, SID, out, tmp_path) == {}
    path = tmp_path / "warfarin.json"
    path.write_text(path.read_text().replace("INHIBITOR", "AGONIST"))
    changed = compare(conn, SID, out, tmp_path)
    assert list(changed) == ["warfarin"] and "AGONIST" in changed["warfarin"]


def test_golden_set_has_exactly_two_outcomes():
    for name in GOLDEN:
        got = json.loads((GOLDEN_DIR / f"{name}.json").read_text())
        assert got["resolution"]["status"] == "resolved"
        assert got["has_slice"] == (got["slice"] is not None)
        assert got["has_slice"] == (name not in ("cisplatin", "no_record"))
        for e in (got["slice"] or {"edges": []})["edges"]:
            assert e["source_db"] and e["source_record_id"] and e["refs"]


def test_coverage_report(db):
    conn, out = db
    c = coverage(conn, SID)
    assert 0 < c["molecules_with_a_edges"] <= len(list((out / SID).iterdir()))
    assert 0 < c["a_edges_without_literature"] + c["a_edges_with_three_refs"] <= c["a_edges"]
    assert f"{c['a_edges']:,}" in report(SID, c)
