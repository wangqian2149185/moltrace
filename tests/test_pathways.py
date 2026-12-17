"""M2 · P4：PharmGKB 通路。样本取自真实快照。"""

import os
from pathlib import Path

import pytest

from etl.normalize.organs import organ_of_cell_type
from etl.normalize.pathways import build, inchikey, reaction_class, record_id

RAW = Path(__file__).parent / "fixtures" / "resolver"
DSN = os.environ.get("MOLTRACE_TEST_DSN")


@pytest.fixture(scope="module")
def built():
    if not (RAW / "pharmgkb" / "pathways-tsv.zip").exists():
        pytest.skip("pathway fixture not present")
    reactions, regulation, gaps, stats = build(RAW)
    return {r["source_record_id"]: r for r in reactions}, regulation, gaps, stats


def test_acetaminophen_metabolism_is_a_reaction_with_enzymes_and_literature(built):
    reactions, _, _, _ = built
    step = next(
        r
        for r in reactions.values()
        if {p[3] for p in r["participants"]} >= {"acetaminophen", "NAPQI"}
    )
    assert step["kind"] == "conversion"
    assert step["class"] == "metabolism"
    assert step["organ_uberon"] == "UBERON:0002107"  # 肝脏，由 hepatocyte 映射
    assert step["organ_basis"] == "cell_type_ontology"
    enzymes = {p[3] for p in step["participants"] if p[0] == "enzyme"}
    assert {"CYP2E1", "CYP1A2"} <= enzymes
    assert step["pmids"] == ["19219744", "11866476"] or set(step["pmids"]) >= {"11866476"}


def test_regulation_becomes_an_edge_not_a_reaction(built):
    reactions, regulation, _, _ = built
    assert not any(r["kind"] in ("activation", "inhibition") for r in reactions.values())
    assert all(e["interaction"] in ("ACTIVATOR", "INHIBITOR") for e in regulation)
    assert all(e["pmids"] for e in regulation)


def test_every_reaction_has_substrate_product_and_literature(built):
    reactions, _, _, _ = built
    for r in reactions.values():
        roles = {p[0] for p in r["participants"]}
        assert roles & {"substrate", "product"}
        assert r["pmids"], r["source_record_id"]


def test_every_dropped_row_keeps_a_reason(built):
    """每一行要么入库，要么留下原因（R2）。"""
    _, _, gaps, stats = built
    assert stats["rows"] == stats["rows_kept"] + stats["rows_dropped"]
    assert stats["rows_dropped"] == sum(1 for g in gaps if g["reason"] != "enzyme_not_in_uniprot")
    assert all(g["reason"] and g["pathway_id"] for g in gaps)


def test_record_id_is_stable_and_order_independent():
    row = {
        "pathway_id": "PA1",
        "From": "a",
        "To": "b",
        "Reaction Type": "Transport",
        "Controller": "",
        "Control Type": "",
        "Cell Type": "hepatocyte",
    }
    assert record_id(row) == record_id(dict(reversed(list(row.items()))))
    assert record_id(row) != record_id({**row, "To": "c"})


@pytest.mark.parametrize(
    "cell,organ",
    [
        ("hepatocyte", "UBERON:0002107"),
        ("Hepatocyte", "UBERON:0002107"),
        ("hepatocyte, null", "UBERON:0002107"),
        ("cardiac muscle cell", None),  # 只到「初级循环器官」，向下推到心脏属于推断
        ("null", None),
        ("", None),
        ("not a cell type", None),
    ],
)
def test_cell_type_maps_upwards_only(cell, organ):
    assert organ_of_cell_type(RAW, cell)[0] == organ


@pytest.mark.parametrize(
    "pk,pd,kind,cls",
    [
        (True, False, "conversion", "metabolism"),
        (False, True, "conversion", "pharmacodynamics"),
        (True, True, "conversion", "metabolism"),
        (True, True, "regulation", "pharmacodynamics"),
        (False, False, "conversion", "other"),
    ],
)
def test_pathway_class_comes_from_the_source_label(pk, pd, kind, cls):
    assert reaction_class({"pk": pk, "pd": pd}, kind) == cls


def test_inchikey_only_from_a_real_structure():
    assert inchikey("InChI=1S/C8H9NO2/c1-6(10)9-7-2-4-8(11)5-3-7/h2-5,11H,1H3,(H,9,10)").startswith(
        "RZVAJINKPMORJF"
    )
    assert inchikey("") == "" and inchikey("not an inchi") == ""
