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


# ---- M2 · 反应表 ----


def add_reaction(c, tier="A", source_db="pharmgkb", parts=("substrate", "product"), evidence=True):
    rid, _ = c.execute(
        """INSERT INTO reaction (snapshot_id, source_db, source_record_id, pathway_id, kind,
                                 class, tier, share_alike, no_sale)
           VALUES (%s, %s, 'r1', 'PA1', 'conversion', 'metabolism', %s, true, true)
           RETURNING id, source_db""",
        (SID, source_db, tier),
    ).fetchone()
    for i, role in enumerate(parts):
        c.execute(
            "INSERT INTO reaction_participant VALUES (%s, %s, %s, %s, 'n', 'PA2')",
            (rid, source_db, role, add_entity(c, f"Q{source_db}{i}{role}")),
        )
    if evidence:
        c.execute(
            "INSERT INTO reaction_evidence (reaction_id, source_db, kind, ref_id, from_db)"
            " VALUES (%s, %s, 'pmid', '1', 'pharmgkb')",
            (rid, source_db),
        )
    return rid


def test_complete_reaction_accepted(conn):
    add_reaction(conn)
    check(conn)


@pytest.mark.parametrize("tier", ["A", "B", "C"])
def test_reaction_without_evidence_rejected(conn, tier):
    add_reaction(conn, tier=tier, evidence=False)
    with rejects("R3"):
        check(conn)


@pytest.mark.parametrize("parts", [(), ("enzyme",)])
def test_reaction_without_substrate_or_product_rejected(conn, parts):
    add_reaction(conn, parts=parts)
    with rejects("R4"):
        check(conn)


def test_removing_the_last_evidence_is_rejected(conn):
    rid = add_reaction(conn)
    check(conn)
    conn.execute("DELETE FROM reaction_evidence WHERE reaction_id = %s", (rid,))
    with rejects("R3"):
        check(conn)


def test_each_source_lands_in_its_own_partition(conn):
    """许可隔离：删掉一个来源的分区不影响其他来源（DECISIONS.md 2026-12-17）。"""
    add_reaction(conn, source_db="pharmgkb")
    add_reaction(conn, source_db="reactome")
    check(conn)
    rows = conn.execute(
        "SELECT source_db, count(*) FROM reaction WHERE snapshot_id = %s GROUP BY 1 ORDER BY 1",
        (SID,),
    ).fetchall()
    assert rows == [("pharmgkb", 1), ("reactome", 1)]
    assert conn.execute(
        "SELECT count(*) FROM reaction_pharmgkb WHERE snapshot_id = %s", (SID,)
    ).fetchone() == (1,)


def test_unknown_source_has_no_partition(conn):
    import psycopg

    with pytest.raises(psycopg.errors.CheckViolation, match="partition"):
        add_reaction(conn, source_db="kegg")


def test_organ_must_say_where_it_came_from(conn):
    with rejects("organ_needs_basis"):
        conn.execute(
            """INSERT INTO reaction (snapshot_id, source_db, source_record_id, pathway_id, kind,
                                     class, tier, organ_uberon)
               VALUES (%s, 'pharmgkb', 'r9', 'PA1', 'conversion', 'metabolism', 'A',
                       'UBERON:0002107')""",
            (SID,),
        )


def test_same_pair_may_differ_by_pathway_class(conn):
    a, b = add_entity(conn, "P9"), add_entity(conn, "P8")
    for cls in ("pharmacodynamics", "metabolism"):
        eid = conn.execute(
            """INSERT INTO edge (snapshot_id, source_entity, target_entity, interaction, class,
                                 tier) VALUES (%s, %s, %s, 'INHIBITOR', %s, 'A') RETURNING id""",
            (SID, a, b, cls),
        ).fetchone()[0]
        conn.execute("INSERT INTO edge_source VALUES (%s, 'test', 'r1')", (eid,))
        conn.execute(
            "INSERT INTO evidence (edge_id, kind, ref_id, from_db)"
            " VALUES (%s, 'pmid', '1', 'test')",
            (eid,),
        )
    check(conn)


# ---- M3 · 毒理级联 ----


def add_event(c, name, level="Molecular", tier="A", evidence=True):
    eid, _ = c.execute(
        """INSERT INTO tox_event (snapshot_id, source_db, source_record_id, title, level, tier)
           VALUES (%s, 'aopwiki', %s, 'e', %s, %s) RETURNING id, source_db""",
        (SID, name, level, tier),
    ).fetchone()
    if evidence:
        c.execute(
            "INSERT INTO tox_evidence (source_db, object_kind, object_id, kind, ref_id, from_db)"
            " VALUES ('aopwiki', 'event', %s, 'db_record', %s, 'aopwiki')",
            (eid, name),
        )
    return eid


def add_aop(c, licence="BY-SA", mie=True, tier="A", evidence=True):
    aid, _ = c.execute(
        """INSERT INTO tox_aop (snapshot_id, source_db, source_record_id, title, licence,
                                human_basis, tier)
           VALUES (%s, 'aopwiki', 'a1', 't', %s, 'ncbi_taxon_9606', %s) RETURNING id, source_db""",
        (SID, licence, tier),
    ).fetchone()
    if evidence:
        c.execute(
            "INSERT INTO tox_evidence (source_db, object_kind, object_id, kind, ref_id, from_db)"
            " VALUES ('aopwiki', 'aop', %s, 'db_record', 'aop-1', 'aopwiki')",
            (aid,),
        )
    if mie:
        c.execute(
            "INSERT INTO tox_aop_member VALUES (%s, 'aopwiki', %s, 'mie')",
            (aid, add_event(c, "ke-mie")),
        )
    return aid


def test_complete_cascade_accepted(conn):
    aid = add_aop(conn)
    up, down = add_event(conn, "ke-1"), add_event(conn, "ke-2", level="Organ")
    rid, _ = conn.execute(
        """INSERT INTO tox_relation (snapshot_id, source_db, source_record_id,
                                     upstream_event, downstream_event, tier)
           VALUES (%s, 'aopwiki', 'ker-1', %s, %s, 'A') RETURNING id, source_db""",
        (SID, up, down),
    ).fetchone()
    conn.execute(
        "INSERT INTO tox_evidence (source_db, object_kind, object_id, kind, ref_id, from_db)"
        " VALUES ('aopwiki', 'relation', %s, 'db_record', 'ker-1', 'aopwiki')",
        (rid,),
    )
    conn.execute(
        "INSERT INTO tox_aop_relation VALUES (%s, 'aopwiki', %s, 'adjacent', 'High')",
        (aid, rid),
    )
    check(conn)


@pytest.mark.parametrize("tier", ["A", "B", "C"])
def test_tox_relation_without_evidence_rejected(conn, tier):
    up, down = add_event(conn, "ke-1"), add_event(conn, "ke-2")
    conn.execute(
        """INSERT INTO tox_relation (snapshot_id, source_db, source_record_id,
                                     upstream_event, downstream_event, tier)
           VALUES (%s, 'aopwiki', 'ker-1', %s, %s, %s)""",
        (SID, up, down, tier),
    )
    with rejects("R3"):
        check(conn)


def test_aop_without_a_molecular_initiating_event_rejected(conn):
    add_aop(conn, mie=False)
    with rejects("R4"):
        check(conn)


def test_aop_reserving_all_rights_is_rejected(conn):
    """许可逐条判断：保留所有权利的 AOP 根本不该进库。"""
    with rejects("licence"):
        add_aop(conn, licence="All rights reserved")


def test_aop_must_say_why_it_applies_to_humans(conn):
    with rejects("human_basis"):
        conn.execute(
            """INSERT INTO tox_aop (snapshot_id, source_db, source_record_id, title, licence,
                                    human_basis, tier)
               VALUES (%s, 'aopwiki', 'a2', 't', 'BY-SA', 'same_family_so_probably', 'A')""",
            (SID,),
        )


def test_a_relation_may_not_point_at_itself(conn):
    ev = add_event(conn, "ke-1")
    with rejects("not_self"):
        conn.execute(
            """INSERT INTO tox_relation (snapshot_id, source_db, source_record_id,
                                         upstream_event, downstream_event, tier)
               VALUES (%s, 'aopwiki', 'ker-x', %s, %s, 'A')""",
            (SID, ev, ev),
        )


def test_removing_the_last_cascade_evidence_is_rejected(conn):
    aid = add_aop(conn)
    check(conn)
    conn.execute("DELETE FROM tox_evidence WHERE object_kind = 'aop' AND object_id = %s", (aid,))
    with rejects("R3"):
        check(conn)
