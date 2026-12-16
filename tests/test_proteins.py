"""T4 验收。设 MOLTRACE_SNAPSHOT 时在完整快照上再跑一遍同样的断言。"""

import os
import re
from pathlib import Path

import pytest

from etl.normalize.proteins import basis, load_proteins, read_subcell

DSN = os.environ.get("MOLTRACE_TEST_DSN")
FULL = os.environ.get("MOLTRACE_SNAPSHOT")
RAW = Path(__file__).parent / "fixtures" / "resolver"
SID = "pytest-proteins"

ER_MEMBRANE, MITO_INNER_MEMBRANE = "GO:0005789", "GO:0005743"


@pytest.fixture(scope="module", params=["fixture", "full"])
def db(request):
    import psycopg

    if request.param == "full":
        if not FULL:
            pytest.skip("MOLTRACE_SNAPSHOT not set")
        dsn, sid = FULL.split("|")
        with psycopg.connect(dsn) as conn:
            conn.read_only = True
            yield conn, sid
        return
    if not DSN:
        pytest.skip("MOLTRACE_TEST_DSN not set")
    with psycopg.connect(DSN) as conn:
        conn.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
        load_proteins(conn, SID, RAW)
        yield conn, SID
        conn.rollback()


def protein(db, accession):
    conn, sid = db
    return conn.execute(
        """SELECT pdb_ids, cc_go FROM entity
           WHERE snapshot_id = %s AND type = 'protein' AND primary_id = %s""",
        (sid, accession),
    ).fetchone()


def located(db, accession):
    conn, sid = db
    return conn.execute(
        """SELECT l.name, l.cc_go, l.basis, l.evidence, l.note
           FROM protein_location l JOIN entity e ON e.id = l.entity_id
           WHERE e.snapshot_id = %s AND e.primary_id = %s ORDER BY l.id""",
        (sid, accession),
    ).fetchall()


def test_cyp2e1_structures_and_dual_location(db):
    pdb_ids, _ = protein(db, "P05181")
    assert len(pdb_ids) == 6
    assert {ER_MEMBRANE, MITO_INNER_MEMBRANE} <= {
        g for _, go, *_ in located(db, "P05181") for g in go or []
    }


def test_cyp2e1_locations_are_kept_apart_from_direct_evidence(db):
    """两处定位都依据大鼠 P05182 写成：保留并注明依据，不进入 cc_go。"""
    rows = located(db, "P05181")
    assert {b for _, _, b, _, _ in rows} == {"by_similarity"}
    assert {e["id"] for *_, ev, _ in rows for e in ev} == {"P05182"}
    assert protein(db, "P05181")[1] == []
    assert any(note and "mitochondria" in note for *_, note in rows)


@pytest.mark.parametrize("accession", ["P22309", "P19224", "O00519"])
def test_no_structure_is_an_empty_array_not_null(db, accession):
    assert protein(db, accession)[0] == []


def test_cc_go_only_holds_direct_evidence(db):
    conn, sid = db
    mismatched = conn.execute(
        """SELECT count(*) FROM entity e WHERE e.snapshot_id = %s AND e.type = 'protein'
           AND e.cc_go IS DISTINCT FROM ARRAY(
             SELECT DISTINCT g COLLATE "C" FROM protein_location l, unnest(l.cc_go) g
             WHERE l.entity_id = e.id AND l.basis = 'direct' ORDER BY 1)""",
        (sid,),
    ).fetchone()[0]
    assert mismatched == 0


def test_go_ids_are_current_cellular_components(db):
    conn, sid = db
    if sid == SID:
        pytest.skip("needs the full GO file")
    obo = (Path(__file__).parents[1] / "data" / "raw" / sid / "go" / "go-basic.obo").read_text()
    current = {
        re.search(r"^id: (\S+)", t, re.M)[1]
        for t in obo.split("\n[Term]\n")[1:]
        if "\nnamespace: cellular_component" in t and "\nis_obsolete: true" not in t
    }
    used = {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT unnest(l.cc_go) FROM protein_location l
               JOIN entity e ON e.id = l.entity_id WHERE e.snapshot_id = %s""",
            (sid,),
        )
    }
    assert used and used <= current


def test_reload_is_idempotent(db):
    conn, sid = db
    if sid != SID:
        pytest.skip("read-only on the full snapshot")

    def dump():
        return conn.execute(
            """SELECT e.id, e.pdb_ids, e.cc_go, l.name, l.basis, l.note
               FROM entity e LEFT JOIN protein_location l ON l.entity_id = e.id
               WHERE e.snapshot_id = %s ORDER BY e.id, l.id""",
            (sid,),
        ).fetchall()

    before = dump()
    load_proteins(conn, sid, RAW)
    assert dump() == before


@pytest.mark.parametrize(
    "codes,expected",
    [
        ([], "unspecified"),
        (["ECO:0000250", "ECO:0000269"], "direct"),
        (["ECO:0000255", "ECO:0000250"], "by_similarity"),
        (["ECO:0000255"], "sequence_model"),
    ],
)
def test_basis(codes, expected):
    assert basis([{"evidenceCode": c} for c in codes]) == expected


def test_unknown_evidence_code_and_wrong_release_are_errors():
    with pytest.raises(ValueError):
        basis([{"evidenceCode": "ECO:9999999"}])
    with pytest.raises(ValueError):
        read_subcell("1999_01")
