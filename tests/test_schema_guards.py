"""R3 / R4 的数据库级兜底。每个测试都在事务内进行并回滚，不留数据。"""

import os

import pytest

DSN = os.environ.get("MOLTRACE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="MOLTRACE_TEST_DSN not set")

SID = "pytest-guards"


@pytest.fixture
def conn():
    import psycopg

    c = psycopg.connect(DSN)
    c.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
    yield c
    c.rollback()
    c.close()


def add_entity(c, primary_id, source_db="test", source_record_id="r1"):
    return c.execute(
        """INSERT INTO entity
             (snapshot_id, type, primary_id, name_en, source_db, source_record_id, tier)
           VALUES (%s, 'protein', %s, 'n', %s, %s, 'A') RETURNING id""",
        (SID, primary_id, source_db, source_record_id),
    ).fetchone()[0]


def add_edge(c, tier="A", source=True, evidence=True):
    a, b = add_entity(c, "P1"), add_entity(c, "P2")
    eid = c.execute(
        """INSERT INTO edge (snapshot_id, source_entity, target_entity, interaction, class, tier)
           VALUES (%s, %s, %s, 'INHIBITOR', 'pharmacodynamics', %s) RETURNING id""",
        (SID, a, b, tier),
    ).fetchone()[0]
    if source:
        c.execute("INSERT INTO edge_source VALUES (%s, 'test', 'r1')", (eid,))
    if evidence:
        c.execute(
            "INSERT INTO evidence (edge_id, kind, ref_id, from_db)"
            " VALUES (%s, 'pmid', '1', 'test')",
            (eid,),
        )
    return eid


def check(c):
    """立即执行延迟约束，等价于提交时的检查。"""
    c.execute("SET CONSTRAINTS ALL IMMEDIATE")
    c.execute("SET CONSTRAINTS ALL DEFERRED")


def rejects(match):
    import psycopg

    return pytest.raises(psycopg.errors.CheckViolation, match=match)


def test_complete_edge_accepted(conn):
    add_edge(conn)
    check(conn)


@pytest.mark.parametrize("tier", ["A", "B", "C"])
def test_edge_without_evidence_rejected(conn, tier):
    add_edge(conn, tier=tier, evidence=False)
    with rejects("R3"):
        check(conn)


def test_tier_d_edge_may_lack_evidence(conn):
    add_edge(conn, tier="D", evidence=False)
    check(conn)


@pytest.mark.parametrize("tier", ["A", "D"])
def test_edge_without_source_rejected(conn, tier):
    add_edge(conn, tier=tier, source=False)
    with rejects("R4"):
        check(conn)


@pytest.mark.parametrize("table,rule", [("evidence", "R3"), ("edge_source", "R4")])
def test_removing_last_support_rejected(conn, table, rule):
    eid = add_edge(conn)
    check(conn)
    conn.execute(f"DELETE FROM {table} WHERE edge_id = %s", (eid,))
    with rejects(rule):
        check(conn)


def test_deleting_whole_edge_allowed(conn):
    eid = add_edge(conn)
    check(conn)
    conn.execute("DELETE FROM edge WHERE id = %s", (eid,))
    check(conn)


@pytest.mark.parametrize("field", ["primary_id", "source_db", "source_record_id"])
def test_blank_entity_provenance_rejected(conn, field):
    with rejects("entity_provenance_nonempty"):
        add_entity(conn, **{"primary_id": "P1", field: " "})


def test_entity_pdb_null_and_empty_stay_distinct(conn):
    eid = add_entity(conn, "P1")
    q = "SELECT pdb_ids IS NULL FROM entity WHERE id = %s"
    assert conn.execute(q, (eid,)).fetchone()[0] is True
    conn.execute("UPDATE entity SET pdb_ids = '{}' WHERE id = %s", (eid,))
    assert conn.execute(q, (eid,)).fetchone()[0] is False
