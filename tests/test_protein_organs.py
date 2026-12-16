"""T5：人工整理的器官小表。"""

import os
from pathlib import Path

import pytest

from etl.normalize.protein_organs import load_protein_organs, read_rows
from etl.normalize.proteins import load_proteins
from precompute.organs import LABELS

DSN = os.environ.get("MOLTRACE_TEST_DSN")
RAW = Path(__file__).parent / "fixtures" / "resolver"
SID = "pytest-organs"


@pytest.fixture
def conn():
    import psycopg

    if not DSN:
        pytest.skip("MOLTRACE_TEST_DSN not set")
    with psycopg.connect(DSN) as c:
        c.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
        load_proteins(c, SID, RAW)
        yield c
        c.rollback()


def test_rows_are_drawable():
    assert all(r["organ_uberon"].replace(":", "_") in LABELS for r in read_rows())


def test_loaded_as_manual_tier_c_and_idempotent(conn):
    for _ in range(2):
        load_protein_organs(conn, SID, RAW)
    got = conn.execute(
        """SELECT e.primary_id, o.organ_uberon, o.source_db, o.tier::text FROM protein_organ o
           JOIN entity e ON e.id = o.entity_id WHERE e.snapshot_id = %s""",
        (SID,),
    ).fetchall()
    assert {g[:2] for g in got} == {(r["accession"], r["organ_uberon"]) for r in read_rows()}
    assert {g[2:] for g in got} == {("manual_curation", "C")}


@pytest.mark.parametrize("column,value", [("tier", "A"), ("pmids", "{}"), ("source_db", "chembl")])
def test_cannot_pose_as_curated_or_lack_evidence(conn, column, value):
    import psycopg

    load_protein_organs(conn, SID, RAW)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(f"UPDATE protein_organ SET {column} = %s", (value,))


def test_rows_without_pmids_are_rejected(tmp_path):
    p = tmp_path / "t.tsv"
    p.write_text("accession\torgan_uberon\tpmids\treviewed_on\nP1\tUBERON:0002107\t\t2026-12-16\n")
    with pytest.raises(ValueError):
        read_rows(p)
