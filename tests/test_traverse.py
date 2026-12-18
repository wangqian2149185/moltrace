"""M3 · P6：B 级确定性遍历。规则取自 etl/merge/traversal.toml，不在测试里另写一套。"""

from pathlib import Path

import pytest

from etl.merge.traverse import RULES_PATH, Rules, load_rules, walk

APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"
M1 = "AAAAAAAAAAAAAA-AAAAAAAAAA-A"
M2 = "BBBBBBBBBBBBBB-BBBBBBBBBB-B"
M3 = "CCCCCCCCCCCCCC-CCCCCCCCCC-C"
WATER = "XLYOFNOQVPJJNP-UHFFFAOYSA-N"


def step(src, dst, record, organ=None, cc=()):
    return {
        "reaction_id": hash((src, dst, record)) % 10_000,
        "source_db": "test",
        "source_record_id": record,
        "organ_uberon": organ,
        "cc_go": list(cc),
        "src": src,
        "dst": dst,
        "src_name": src,
        "dst_name": dst,
    }


def rules(**kw):
    base = {
        "max_hop": 2,
        "follow_tiers": ("A",),
        "cross_compartment": True,
        "cross_organ": False,
        "cofactors": {WATER: "WATER"},
    }
    return Rules(**{**base, **kw})


def test_the_shipped_rules_load_and_default_to_two_hops():
    got = load_rules(RULES_PATH)
    assert got.max_hop == 2  # 改默认值要在 DECISIONS.md 记理由（CLAUDE.md §4）
    assert got.follow_tiers == ("A",)
    assert WATER in got.cofactors


def test_b_may_not_be_derived_from_b(tmp_path: Path):
    bad = tmp_path / "t.toml"
    bad.write_text(
        'max_hop = 2\nfollow_tiers = ["A", "B"]\n'
        "cross_compartment = true\ncross_organ = false\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="B 级只能由 A 级派生"):
        load_rules(bad)


def test_max_hop_is_the_limit():
    steps = [step(APAP, M1, "r1"), step(M1, M2, "r2"), step(M2, M3, "r3")]
    got = walk(steps, APAP, rules(max_hop=2))
    assert set(got) == {M1, M2}
    assert [s["source_record_id"] for s in got[M2]] == ["r1", "r2"]
    assert set(walk(steps, APAP, rules(max_hop=1))) == {M1}


def test_a_cofactor_is_not_a_place_to_continue_from():
    """水参与上千步反应，顺着它走能把任意两个分子连起来。"""
    steps = [step(APAP, WATER, "r1"), step(WATER, M2, "r2")]
    assert walk(steps, APAP, rules()) == {}


def test_two_steps_in_different_organs_do_not_chain():
    steps = [
        step(APAP, M1, "r1", organ="UBERON:0002107"),
        step(M1, M2, "r2", organ="UBERON:0002113"),
    ]
    assert set(walk(steps, APAP, rules(cross_organ=False))) == {M1}
    assert set(walk(steps, APAP, rules(cross_organ=True))) == {M1, M2}


def test_a_step_without_an_organ_is_not_a_conflict():
    steps = [step(APAP, M1, "r1", organ="UBERON:0002107"), step(M1, M2, "r2")]
    assert set(walk(steps, APAP, rules(cross_organ=False))) == {M1, M2}


def test_the_result_does_not_depend_on_input_order():
    steps = [step(APAP, M1, "r2"), step(APAP, M1, "r1"), step(M1, M2, "r3")]
    first = walk(steps, APAP, rules())
    second = walk(list(reversed(steps)), APAP, rules())
    assert [s["source_record_id"] for s in first[M1]] == ["r1"]
    assert {k: [s["source_record_id"] for s in v] for k, v in first.items()} == {
        k: [s["source_record_id"] for s in v] for k, v in second.items()
    }


def test_a_loop_does_not_walk_back_to_the_start():
    steps = [step(APAP, M1, "r1"), step(M1, APAP, "r2")]
    assert set(walk(steps, APAP, rules())) == {M1}


def test_every_step_keeps_its_reaction_record():
    """每条 B 级边都要能回溯到它的 A 级起点和每一步的反应 ID（CLAUDE.md §4）。"""
    steps = [step(APAP, M1, "r1"), step(M1, M2, "r2")]
    got = walk(steps, APAP, rules())
    assert [(s["source_db"], s["source_record_id"]) for s in got[M2]] == [
        ("test", "r1"),
        ("test", "r2"),
    ]
