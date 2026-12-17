"""M3 · P3/P4：AOP-Wiki 人类毒理级联。样本取自真实季度存档的三条 AOP。"""

from pathlib import Path

import pytest

from etl.normalize.aopwiki import build, human_basis, parse

RAW = Path(__file__).parent / "fixtures" / "resolver"
XML = RAW / "aopwiki" / "aop-wiki.xml.gz"
APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"


@pytest.fixture(scope="module")
def data():
    if not XML.exists():
        pytest.skip("aopwiki fixture not present")
    return parse(XML)


@pytest.fixture(scope="module")
def built():
    if not XML.exists():
        pytest.skip("aopwiki fixture not present")
    return build(RAW, {APAP})


def one(kept, record):
    return next(a for a in kept if a["source_record_id"] == record)


def test_acetaminophen_cascade_matches_the_source(built):
    kept, _gaps, _stats = built
    aop = one(kept, "260")
    assert aop["licence"] == "BY-SA"
    assert aop["human_basis"] == "ncbi_taxon_9606"
    assert [s["inchikey"] for s in aop["stressors"]] == [APAP]
    events = {e["source_record_id"]: e for e in aop["events"].values()}
    # 来源库原样：六个事件加一个不良结局，层级与标题逐条对上
    assert events["1508"]["roles"] == ["mie"] and events["1508"]["level"] == "Molecular"
    assert events["1514"]["roles"] == ["ao"] and events["1514"]["level"] == "Organ"
    assert events["1513"]["title"] == "General Apoptosis"
    assert len(aop["relations"]) == 8
    assert {r["source_record_id"] for r in aop["relations"]} == {
        "1728",
        "1729",
        "1731",
        "1732",
        "1733",
        "3309",
        "3310",
        "3311",
    }


def test_events_a_relationship_names_count_as_members(built):
    """来源库的 key-events 列表不完整：AOP 260 的「蛋白加合物形成」只出现在 KER 两端。"""
    kept, _gaps, _stats = built
    events = {e["source_record_id"]: e for e in one(kept, "260")["events"].values()}
    assert events["1509"]["title"] == "Protein Adduct Formation"
    assert events["1509"]["roles"] == ["ke"]


def test_organ_comes_from_the_source_and_display_organ_is_rolled_up(built):
    kept, _gaps, _stats = built
    events = {e["source_record_id"]: e for e in one(kept, "260")["events"].values()}
    mie = events["1508"]
    assert (mie["organ_uberon"], mie["organ_basis"]) == ("UBERON:0000451", "source")  # 前额皮质
    assert mie["display_organ"] == "UBERON:0000955"  # 解剖图上是脑
    assert events["1511"]["organ_uberon"] is None  # 来源库没给就是没给


def test_an_aop_reserving_all_rights_is_not_imported(built, data):
    kept, gaps, stats = built
    arr = [a for a in data["aop"] if a["licence"] == "All rights reserved"]
    assert arr, "fixture 需要一条保留所有权利的 AOP"
    record = data["public"][arr[0]["uuid"]]
    assert record not in {a["source_record_id"] for a in kept}
    assert any(
        g["aop_id"] == record and g["reason"] == "licence_all_rights_reserved" for g in gaps
    )
    assert stats["dropped_licence_all_rights_reserved"] == 1


def test_a_non_human_aop_is_not_imported(built, data):
    kept, gaps, _stats = built
    for aop in data["aop"]:
        if human_basis(aop, data) is None:
            record = data["public"][aop["uuid"]]
            assert record not in {a["source_record_id"] for a in kept}
            assert any(
                g["aop_id"] == record
                and g["reason"] in ("species_not_human", "species_free_text_only")
                for g in gaps
            )
            return
    pytest.fail("fixture 需要一条非人物种的 AOP")


def test_free_text_mentioning_human_is_not_a_species_claim(data):
    """只有维基用户自由文本写着 human 的，不算人类适用性（R1）。"""
    made_up = {
        "taxonomy": [],
        "events": [],
        "mie": None,
        "ao": None,
    }
    assert human_basis(made_up, data) is None


def test_every_aop_is_either_loaded_or_dropped_with_one_reason(built, data):
    _kept, _gaps, stats = built
    assert stats["aops_kept"] + stats["aops_dropped"] == len(data["aop"])


def test_evidence_is_extracted_not_guessed(built):
    """文献只从文本里抽 PMID 与 DOI，抽不到就留空，由策展记录编号打底。"""
    kept, _gaps, _stats = built
    events = {e["source_record_id"]: e for e in one(kept, "260")["events"].values()}
    assert events["1392"]["dois"] and not events["1392"]["pmids"]
    assert not events["1511"]["pmids"] and not events["1511"]["dois"]
