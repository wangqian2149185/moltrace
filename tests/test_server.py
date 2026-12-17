"""T7：本地服务。查询只有三种结局：切片、带原因的无数据、解析失败。"""

import os
from pathlib import Path

import pytest

from etl.normalize.compounds import load_compounds
from etl.normalize.mechanisms import load_mechanisms
from etl.normalize.pathways import load_pathways
from etl.normalize.protein_organs import load_protein_organs
from etl.normalize.proteins import load_proteins
from etl.normalize.reactome import load_reactome
from precompute.slices import write_slices
from web.server import PUBLIC, lookup

DSN = os.environ.get("MOLTRACE_TEST_DSN")
RAW = Path(__file__).parent / "fixtures" / "resolver"
SID = "pytest-server"


@pytest.mark.parametrize(
    "path",
    ["/web/index.html", "/web/app.js", "/web/assets/organs.json", "/data/slices/s-r2/AB-C.json"],
)
def test_public_files_are_served(path):
    assert PUBLIC.fullmatch(path)


@pytest.mark.parametrize(
    "path",
    [
        "/.git/config",
        "/web/server.py",
        "/data/raw/x",
        "/web/../CLAUDE.md",
        "/data/slices/../A.json",
    ],
)
def test_other_files_are_not_served(path):
    assert not PUBLIC.fullmatch(path)


@pytest.fixture(scope="module")
def ask(tmp_path_factory):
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
        ):
            load(conn, SID, RAW)
        write_slices(conn, SID, out / SID)
        yield lambda q: lookup(conn, SID, q, out)
        conn.rollback()


def test_molecule_with_data_has_a_slice(ask):
    got = ask("对乙酰氨基酚")
    assert got["has_slice"] and got["gaps"] == []


def test_molecule_without_a_drawable_target_reports_why(ask):
    got = ask("顺铂")
    assert got["resolution"]["status"] == "resolved"
    assert not got["has_slice"]
    assert [g["reason"] for g in got["gaps"]] == ["target_not_protein"]


def test_unknown_name_keeps_reason_and_cas_hint(ask):
    got = ask("不存在的分子名")
    assert got["resolution"]["failure"] == "not_in_snapshot"
    assert "CAS" in got["resolution"]["hint"]
    assert not got["has_slice"]
