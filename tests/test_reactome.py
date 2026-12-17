"""M2 · P5：Reactome 人类 BioPAX。样本取自真实快照的 owl 片段。"""

from pathlib import Path

import pytest

from etl.normalize.reactome import (
    TOP_CLASS,
    XREF_DBS,
    build,
    entity_key,
    members_of,
    parse,
    read_chebi_map,
    stable_id,
)

RAW = Path(__file__).parent / "fixtures" / "reactome"
APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"
NAPQI = "URNSECGXFRDEDC-UHFFFAOYSA-N"


@pytest.fixture(scope="module")
def data():
    if not (RAW / "reactome" / "homo_sapiens.owl.gz").exists():
        pytest.skip("reactome fixture not present")
    return parse(RAW / "reactome" / "homo_sapiens.owl.gz")


@pytest.fixture(scope="module")
def built():
    if not (RAW / "reactome" / "homo_sapiens.owl.gz").exists():
        pytest.skip("reactome fixture not present")
    # 样本里的分子：对乙酰氨基酚、NAPQI、水
    keys = {
        "CHEMBL112": APAP,
        "CHEMBL33232": NAPQI,
        "CHEMBL1098659": "XLYOFNOQVPJJNP-UHFFFAOYSA-N",
    }
    assert set(read_chebi_map(RAW)), "fixture 需要 UniChem 的 ChEBI 子集"
    return build(RAW, keys)


def test_paracetamol_to_napqi_is_imported_with_its_enzymes(built):
    reactions, _, _ = built
    step = next(r for r in reactions if r["source_record_id"] == "R-HSA-76397")
    assert step["kind"] == "conversion"
    assert step["class"] == "metabolism"
    assert step["cc_go"] == ["GO:0005788"]  # 内质网腔
    names = {(p[0], p[2]) for p in step["participants"]}
    assert ("substrate", APAP) in names and ("product", NAPQI) in names
    assert ("enzyme", "P05181") in names  # CYP2E1，由蛋白集合展开
    assert step["pmids"] == ["10741631"]


def test_an_entity_set_expands_to_its_members(data):
    rid = next(
        k for k, v in data["reaction"].items() if stable_id(data, v["xref"]) == "R-HSA-76397"
    )
    controller = next(c for c, controlled, _ in data["catalysis"] if controlled == rid)
    assert entity_key(data, controller) == (None, "no_identifier")
    members = dict(members_of(data, controller))
    assert "P05181" in members and len(members) > 1


def test_kegg_identifiers_are_not_used():
    """R5：Reactome 的 BioPAX 里带 KEGG COMPOUND 编号，一律不认。"""
    assert "COMPOUND" not in XREF_DBS
    assert not any("KEGG" in db.upper() for db in XREF_DBS)


def test_a_reaction_without_literature_is_dropped(built):
    reactions, gaps, stats = built
    assert all(r["pmids"] for r in reactions)
    assert stats.get("gap_no_evidence", 0) == sum(1 for g in gaps if g["reason"] == "no_evidence")
    assert all(g["reason"] and g["pathway_id"] for g in gaps)
    assert stats["reactions_in_source"] >= len(reactions)


def test_class_comes_from_reactomes_own_top_level_pathway():
    assert TOP_CLASS["Metabolism"] == "metabolism"
    assert TOP_CLASS["Transport of small molecules"] == "transport"
    assert "Signaling Pathways" not in TOP_CLASS  # 其余一律记为「未分类」，不猜


def test_compartment_only_when_all_participants_share_one(built):
    reactions, _, _ = built
    for r in reactions:
        assert len(r["cc_go"]) <= 1


def test_pathway_path_is_the_sources_own_hierarchy(built):
    from etl.normalize.reactome import parse, pathway_of, pathway_path

    reactions, _, _ = built
    step = next(r for r in reactions if r["source_record_id"] == "R-HSA-76397")
    assert step["pathway_path"][0] == "Metabolism"
    assert step["pathway_path"][-1] == "CYP2E1 reactions"
    assert len(step["pathway_path"]) == len(set(step["pathway_path"]))
    data = parse(RAW / "reactome" / "homo_sapiens.owl.gz")
    parents = pathway_of(data)
    for rid in data["reaction"]:
        assert len(pathway_path(data, parents, rid)) <= 13
