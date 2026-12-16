"""T3 验收。期望值取自 ChEMBL REST（chembl_CHEMBL112.json），被测数据来自批量 dump，互相核对。

设 MOLTRACE_SNAPSHOT 时在完整快照上再跑一遍同样的断言。
"""

import json
import os
from pathlib import Path

import pytest

from etl.normalize.compounds import load_compounds, read_table
from etl.normalize.mechanisms import REF_KINDS, classify, load_mechanisms
from etl.normalize.proteins import load_proteins

DSN = os.environ.get("MOLTRACE_TEST_DSN")
FULL = os.environ.get("MOLTRACE_SNAPSHOT")
FIXTURES = Path(__file__).parent / "fixtures"
RAW = FIXTURES / "resolver"
SID = "pytest-mechanisms"

APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"
METFORMIN = "XZWYZXLIPXDOLR-UHFFFAOYSA-N"
CLOPIDOGREL = "GKTWGGQPFAXNFI-HNNXBMFYSA-N"
CISPLATIN = "LXZZYRPGZAFOLE-UHFFFAOYSA-L"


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
        load_compounds(conn, SID, RAW)
        load_proteins(conn, SID, RAW)
        load_mechanisms(conn, SID, RAW)
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")  # 触发 R3/R4 检查，等同提交
        conn.execute("SET CONSTRAINTS ALL DEFERRED")
        yield conn, SID
        conn.rollback()


EDGES = """
SELECT p.primary_id, e.interaction, e.class::text, e.tier::text, e.id, s.source_record_id,
       s.share_alike, s.target_id, s.target_name, s.target_type, s.target_members,
       s.description, s.comment, s.molecule_record_id, s.direct_interaction, s.source_db
FROM edge e JOIN entity c ON c.id = e.source_entity JOIN entity p ON p.id = e.target_entity
JOIN edge_source s ON s.edge_id = e.id
WHERE e.snapshot_id = %s AND c.type = 'compound' AND p.type = 'protein' AND c.primary_id = %s
"""


def edges(db, key):
    from psycopg.rows import dict_row

    conn, sid = db
    return conn.cursor(row_factory=dict_row).execute(EDGES, (sid, key)).fetchall()


def gaps(db, key):
    conn, sid = db
    return conn.execute(
        """SELECT source_record_id, reason, target_type, target_organism
           FROM mechanism_gap WHERE snapshot_id = %s AND inchikey = %s""",
        (sid, key),
    ).fetchall()


def test_acetaminophen_matches_chembl_rest_field_by_field(db):
    conn, _ = db
    want = json.loads((FIXTURES / "chembl_CHEMBL112.json").read_text())
    got = edges(db, APAP)
    expected, pmid_pairs = [], set()
    for m in want["mechanisms"]:
        t = want["targets"][m["target_chembl_id"]]
        refs = {
            (REF_KINDS[r["ref_type"]], r["ref_id"], r["ref_url"])
            for r in m["mechanism_refs"]
            if r["ref_type"] in REF_KINDS
        }
        pmid_pairs |= {(m["mec_id"], ref) for kind, ref, _ in refs if kind == "pmid"}
        for c in t["target_components"]:
            expected.append(
                {
                    "primary_id": c["accession"],
                    "interaction": m["action_type"],
                    "class": "pharmacodynamics",
                    "tier": "A",
                    "source_record_id": str(m["mec_id"]),
                    "share_alike": True,
                    "target_id": t["target_chembl_id"],
                    "target_name": t["pref_name"],
                    "target_type": t["target_type"],
                    "target_members": len(t["target_components"]),
                    "description": m["mechanism_of_action"],
                    "comment": m["mechanism_comment"],
                    "molecule_record_id": m["molecule_chembl_id"],
                    "direct_interaction": bool(m["direct_interaction"]),
                    "source_db": "chembl",
                    "evidence": refs,
                }
            )
    for e in got:
        rows = conn.execute(
            "SELECT kind::text, ref_id, url FROM evidence WHERE edge_id = %s", (e.pop("id"),)
        ).fetchall()
        e["evidence"] = set(rows)

    def order(e):
        return e["primary_id"]

    assert sorted(got, key=order) == sorted(expected, key=order)
    assert len({e["source_record_id"] for e in got}) == 3
    assert {e["primary_id"] for e in got} == {"P23219", "P35354", "O00519", "Q8NER1"}
    assert len(pmid_pairs) == 8  # 按机制计；COX 的 5 篇展开后同时支持两条边
    assert gaps(db, APAP) == []


def test_family_marker_is_kept(db):
    cox = [e for e in edges(db, APAP) if e["target_id"] == "CHEMBL2094253"]
    assert {e["primary_id"] for e in cox} == {"P23219", "P35354"}
    assert {(e["target_type"], e["target_members"]) for e in cox} == {("PROTEIN FAMILY", 2)}


def test_salt_records_hang_on_parent(db):
    """ChEMBL 把二甲双胍、氯吡格雷的机制记在盐型上；同一靶点的多个盐型记录合并为一条边。"""
    assert {e["molecule_record_id"] for e in edges(db, METFORMIN)} == {"CHEMBL1703"}
    rows = edges(db, CLOPIDOGREL)
    assert {e["primary_id"] for e in rows} == {"Q9H244"}
    assert len({e["id"] for e in rows}) == 1
    assert len(rows) == 4


def test_non_protein_target_has_a_recorded_reason(db):
    assert edges(db, CISPLATIN) == []
    assert gaps(db, CISPLATIN) == [("1872", "target_not_protein", "NUCLEIC-ACID", "Homo sapiens")]


def test_every_edge_is_marked_share_alike_and_not_backed_by_excluded_sources(db):
    conn, sid = db
    bad = conn.execute(
        """SELECT count(*) FROM edge e JOIN edge_source s ON s.edge_id = e.id
           WHERE e.snapshot_id = %s AND s.source_db = 'chembl' AND NOT s.share_alike""",
        (sid,),
    ).fetchone()[0]
    assert bad == 0
    assert not {"KEGG", "Wikipedia"} & set(REF_KINDS)


def test_interactions_are_chembl_action_types(db):
    conn, sid = db
    raw = RAW if sid == SID else Path(__file__).parents[1] / "data" / "raw" / sid
    vocabulary = {r["action_type"] for r in read_table(raw / "chembl/drug_mechanism.jsonl.gz")}
    used = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT interaction FROM edge WHERE snapshot_id = %s", (sid,)
        )
    }
    assert used and used <= vocabulary


def test_every_mechanism_is_an_edge_or_has_a_reason(db):
    """R2：有结构标识符的分子，其每条机制要么成边，要么有原因。"""
    conn, sid = db
    raw = RAW if sid == SID else Path(__file__).parents[1] / "data" / "raw" / sid
    mechs = {r["mec_id"]: r["molregno"] for r in read_table(raw / "chembl/drug_mechanism.jsonl.gz")}
    ids = {
        r["molregno"]: r["chembl_id"]
        for r in read_table(raw / "chembl/molecule_dictionary.jsonl.gz")
    }
    keyed = {
        r[0]
        for r in conn.execute(
            "SELECT source_record_id FROM compound WHERE snapshot_id = %s", (sid,)
        )
    }
    seen = {
        r[0]
        for r in conn.execute(
            """SELECT s.source_record_id FROM edge_source s JOIN edge e ON e.id = s.edge_id
               WHERE e.snapshot_id = %s AND s.source_db = 'chembl'
               UNION SELECT source_record_id FROM mechanism_gap
               WHERE snapshot_id = %s AND source_db = 'chembl'""",
            (sid, sid),
        )
    }
    assert seen == {mec for mec, mol in mechs.items() if ids[mol] in keyed}


def test_reload_is_idempotent(db):
    conn, sid = db
    if sid != SID:
        pytest.skip("read-only on the full snapshot")

    def dump():
        return (
            sorted(
                (k, e["primary_id"], e["interaction"], e["source_record_id"])
                for k in (APAP, METFORMIN, CLOPIDOGREL)
                for e in edges(db, k)
            ),
            conn.execute(
                """SELECT count(*), (SELECT count(*) FROM mechanism_gap WHERE snapshot_id = %s),
                          (SELECT count(*) FROM entity WHERE snapshot_id = %s)
                   FROM evidence v JOIN edge e ON e.id = v.edge_id WHERE e.snapshot_id = %s""",
                (sid, sid, sid),
            ).fetchone(),
        )

    before = dump()
    load_mechanisms(conn, sid, RAW)
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    conn.execute("SET CONSTRAINTS ALL DEFERRED")
    assert dump() == before


PROTEIN = {"component_type": "PROTEIN"}


@pytest.mark.parametrize(
    "action,target_type,organism,members,reason",
    [
        ("INHIBITOR", "SINGLE PROTEIN", "Homo sapiens", [PROTEIN], None),
        (None, "SINGLE PROTEIN", "Homo sapiens", [PROTEIN], "no_action_type"),
        ("INHIBITOR", "SINGLE PROTEIN", "Escherichia coli", [PROTEIN], "target_not_human"),
        ("INHIBITOR", "NUCLEIC-ACID", "Homo sapiens", [], "target_not_protein"),
        ("INHIBITOR", "PROTEIN FAMILY", "Homo sapiens", [], "target_without_members"),
    ],
)
def test_gap_reasons(action, target_type, organism, members, reason):
    target = {"target_type": target_type, "organism": organism}
    assert classify({"action_type": action}, target, members) == reason


def test_missing_target_is_reported_before_missing_action():
    assert classify({"action_type": None}, None, []) == "no_target_in_source"
