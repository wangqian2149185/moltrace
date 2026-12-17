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
