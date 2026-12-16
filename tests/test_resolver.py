"""T2 验收。默认跑真实样本 fixture；设 MOLTRACE_SNAPSHOT 时在完整快照上再跑一遍同样的断言。"""

import os
from pathlib import Path

import pytest

from etl.normalize.compounds import load_compounds, wikidata_fills
from resolver.resolve import Resolver, mixture_keys
from resolver.terms import is_valid_cas, loose, normalize

DSN = os.environ.get("MOLTRACE_TEST_DSN")
FULL = os.environ.get("MOLTRACE_SNAPSHOT")  # 例 "dbname=moltrace|2026-12-chembl37-..."
RAW = Path(__file__).parent / "fixtures" / "resolver"
SID = "pytest-resolver"

APAP = "RZVAJINKPMORJF-UHFFFAOYSA-N"
CLOPIDOGREL = "GKTWGGQPFAXNFI-HNNXBMFYSA-N"
CLOPIDOGREL_BISULFATE = "FDEODCTUSIWGLK-RSAXXLAASA-N"
CISPLATIN = "LXZZYRPGZAFOLE-UHFFFAOYSA-L"


@pytest.fixture(scope="module", params=["fixture", "full"])
def r(request):
    import psycopg

    if request.param == "full":
        if not FULL:
            pytest.skip("MOLTRACE_SNAPSHOT not set")
        dsn, sid = FULL.split("|")
        with psycopg.connect(dsn) as conn:
            yield Resolver(conn, sid)
        return
    if not DSN:
        pytest.skip("MOLTRACE_TEST_DSN not set")
    with psycopg.connect(DSN) as conn:
        conn.execute("INSERT INTO snapshot (id, source_versions) VALUES (%s, '{}')", (SID,))
        load_compounds(conn, SID, RAW)
        yield Resolver(conn, SID)
        conn.rollback()


# ---- 验收 1：黄金集 8 个分子 ----
@pytest.mark.parametrize(
    "query,key",
    [
        ("对乙酰氨基酚", APAP),
        ("华法林", "PJVWKTKQMONHTI-UHFFFAOYSA-N"),
        ("他克莫司", "QJJXYPPXXYFBGM-LFZNUXCKSA-N"),
        ("二甲双胍", "XZWYZXLIPXDOLR-UHFFFAOYSA-N"),
        ("顺铂", CISPLATIN),
        ("氯吡格雷", CLOPIDOGREL),
        ("秋水仙碱", "IAKHMKGGTNLKSZ-INIZCTEOSA-N"),
    ],
)
def test_golden_set_by_chinese_name(r, query, key):
    res = r.resolve(query)
    assert (res.status, res.compound.inchikey) == ("resolved", key)
    assert res.data_inchikey == key  # 七个都是母体
    assert not res.needs_confirmation


def test_golden_set_compound_without_mechanism(r):
    by_id = r.resolve("CHEMBL6329")
    assert by_id.status == "resolved"
    assert by_id.compound.name_en is None  # 无名称就是无名称，不填占位
    assert r.resolve(by_id.compound.inchikey).compound == by_id.compound


# ---- 验收 2：八种写法命中同一条记录 ----
@pytest.mark.parametrize(
    "query,kind",
    [
        ("对乙酰氨基酚", "name"),
        ("acetaminophen", "name"),
        ("paracetamol", "name"),
        ("APAP", "name"),
        ("103-90-2", "cas"),
        ("CC(=O)Nc1ccc(O)cc1", "smiles"),
        ("CHEMBL112", "chembl_id"),
        ("1983", "pubchem_cid"),
        # 同一分子的其他写法
        ("  Paracetamol ", "name"),
        ("Oc1ccc(NC(C)=O)cc1", "smiles"),
        (APAP, "inchikey"),
        ("InChI=1S/C8H9NO2/c1-6(10)9-7-2-4-8(11)5-3-7/h2-5,11H,1H3,(H,9,10)", "inchi"),
        ("CID 1983", "pubchem_cid"),
    ],
)
def test_all_spellings_hit_the_same_record(r, query, kind):
    res = r.resolve(query)
    assert res.status == "resolved", res
    assert (res.compound.inchikey, res.compound.source_record_id) == (APAP, "CHEMBL112")
    assert res.input_type == kind
    assert res.basis
    assert not res.needs_confirmation


# ---- 验收 3：盐型 ----
@pytest.mark.parametrize("query", ["clopidogrel bisulfate", "CHEMBL1083385"])
def test_salt_shows_itself_but_uses_parent_data(r, query):
    res = r.resolve(query)
    assert res.status == "resolved"
    assert res.compound.inchikey == CLOPIDOGREL_BISULFATE
    assert res.data_inchikey == CLOPIDOGREL == r.resolve("clopidogrel").data_inchikey


def test_salt_name_shared_with_unspecified_stereo_record_is_not_guessed(r):
    # 完整快照里 PubChem 把此名称同时给了无立体标注的 CHEMBL1895693，二者母体不同
    res = r.resolve("Clopidogrel hydrogen sulfate")
    found = [res.compound] if res.compound else [c.compound for c in res.candidates]
    assert CLOPIDOGREL_BISULFATE in {c.inchikey for c in found}
    assert len(found) == (1 if res.status == "resolved" else 2)


@pytest.mark.xfail(strict=True, reason="现有数据源没有此中文盐型名，见 DECISIONS.md 2026-12-16")
def test_salt_by_chinese_name(r):
    assert r.resolve("硫酸氢氯吡格雷").data_inchikey == CLOPIDOGREL


# ---- 验收 4：无效输入 ----
@pytest.mark.parametrize(
    "query,failure",
    [
        ("", "unrecognized_format"),
        ("   ", "unrecognized_format"),
        ("!!!???", "unrecognized_format"),
        ("103-90-3", "unrecognized_format"),  # CAS 校验位错误
        ("CC(=O)Nc1ccc(O)cc", "unrecognized_format"),  # 环未闭合
        ("RZVAJINKPMORJF-UHFFFAOYSA", "unrecognized_format"),  # InChIKey 截断
        ("InChI=1S/not-an-inchi", "unrecognized_format"),
        ("x" * 5000, "unrecognized_format"),
        ("a\x00b", "unrecognized_format"),
        ("不存在的分子名称", "not_in_snapshot"),
        ("zzqxnotamolecule", "not_in_snapshot"),
        ("CHEMBL99999999999", "not_in_snapshot"),
        ("99999999999999999999", "not_in_snapshot"),
        ("AAAAAAAAAAAAAA-BBBBBBBBBB-C", "not_in_snapshot"),
        ("7732-18-4x", "not_in_snapshot"),
        ("'; DROP TABLE compound; --", "not_in_snapshot"),
        ("adalimumab", "no_structure_identifier"),
        ("CHEMBL1201580", "no_structure_identifier"),
        ("gentamicin", "no_structure_identifier"),  # 混合物，不得落到单一组分
    ],
)
def test_invalid_inputs_fail_with_a_reason(r, query, failure):
    res = r.resolve(query)
    assert (res.status, res.failure) == ("failed", failure)
    assert res.message
    assert res.compound is None and not res.candidates


# ---- 查不到名称时引导用户改用 CAS ----
@pytest.mark.parametrize("query", ["硫酸氢氯吡格雷", "zzqxnotamolecule", "!!!???"])
def test_unknown_name_suggests_cas(r, query):
    assert "CAS" in r.resolve(query).hint


def test_unknown_name_is_not_reported_as_unknown_molecule(r):
    # 分子在库里，只是没有这个中文名
    assert r.resolve("硫酸氢氯吡格雷").message == "本快照中没有此名称的记录"


@pytest.mark.parametrize("query", ["103-90-3", "7732-18-5", "adalimumab", "CHEMBL99999999999"])
def test_no_cas_hint_when_it_would_not_help(r, query):
    res = r.resolve(query)
    assert res.status == "resolved" or res.hint is None


@pytest.mark.parametrize(
    "query",
    [
        "CAS 103-90-2",
        "cas:103-90-2",
        "CAS号：103-90-2",
        "CAS No. 103-90-2",
        "１０３－９０－２",
        "103–90–2",
    ],
)
def test_cas_spellings(r, query):
    res = r.resolve(query)
    assert (res.status, res.input_type) == ("resolved", "cas")
    assert res.compound.inchikey == APAP


def test_salt_missing_by_chinese_name_is_reachable_by_cas(r):
    res = r.resolve("120202-66-6")
    assert res.status in ("resolved", "ambiguous")
    found = [res.compound] if res.compound else [c.compound for c in res.candidates]
    assert CLOPIDOGREL_BISULFATE in {c.inchikey for c in found}


# ---- 顺铂 ----
def test_cisplatin_key_comes_from_wikidata_and_structure_needs_confirmation(r):
    assert r.resolve("cisplatin").compound.inchikey_source == "wikidata"
    for smiles in ("N.N.Cl[Pt]Cl", "[NH3]->[Pt](<-[NH3])(Cl)Cl", CISPLATIN):
        res = r.resolve(smiles)
        assert res.compound.source_record_id == "CHEMBL11359"
        assert res.needs_confirmation


def test_transplatin_is_never_resolved_to_cisplatin(r):
    for q in ("transplatin", "CHEMBL1386", "反铂"):
        assert r.resolve(q).status == "failed"


def test_conflicting_wikidata_keys_are_not_used(r):
    assert r.resolve("CHEMBL414804").failure == "no_structure_identifier"


# ---- 混合物 ----
def test_combination_lists_components_without_merging_or_choosing(r):
    res = r.resolve("复方新诺明")
    assert (
        res.compound.source_record_id
        == "CHEMBL58061"
        == r.resolve("CHEMBL58061").compound.source_record_id
    )
    assert [c.compound.name_en for c in res.components] == ["TRIMETHOPRIM", "SULFAMETHOXAZOLE"]
    assert res.data_inchikey == res.compound.inchikey  # 组分的数据不并入复方


@pytest.mark.parametrize("query", ["庆大霉素", "1403-66-3"])
def test_name_hitting_an_unnamed_record_needs_confirmation(r, query):
    res = r.resolve(query)
    assert res.status == "resolved" and res.compound.name_en is None
    assert res.needs_confirmation and any("混合物" in n for n in res.notes)


def test_exact_record_id_needs_no_mixture_confirmation(r):
    assert not r.resolve("CHEMBL329592").needs_confirmation


def test_substance_without_single_structure_suggests_components(r):
    assert "具体组分" in r.resolve("gentamicin").hint
    assert r.resolve("adalimumab").hint is None  # 抗体，不是混合物


@pytest.mark.parametrize(
    "smiles,count",
    [
        ("CCO.CC(C)O", 2),
        ("CCO.CCO", 0),  # 同一分子写了两次
        ("CCO", 0),
        ("[Na+].CC(=O)[O-]", 0),  # 盐
        ("N.N.Cl[Pt]Cl", 0),  # 配合物
        (None, 0),
    ],
)
def test_only_neutral_distinct_molecules_count_as_a_mixture(smiles, count):
    assert len(mixture_keys(smiles)) == count


# ---- 歧义 ----
def test_flat_smiles_offers_stereoisomers_without_choosing(r):
    res = r.resolve("COC(=O)C(c1ccccc1Cl)N1CCc2sccc2C1")
    if res.status == "resolved":  # 完整快照收录了消旋体本身
        assert res.compound.inchikey != CLOPIDOGREL
    else:
        assert res.status == "ambiguous"
        assert CLOPIDOGREL in {c.compound.inchikey for c in res.candidates}


def test_ambiguous_results_never_carry_a_choice(r):
    for q in ("CCO", "warfarin", "tacrolimus", "metformin"):
        res = r.resolve(q)
        assert (res.status == "resolved") == (res.compound is not None)
        assert (res.status == "ambiguous") == (len(res.candidates) > 1)


# ---- 纯函数 ----
def test_normalize_merges_spelling_but_not_substances():
    assert normalize("Para-cetamol ") == normalize("paracetamol")
    assert normalize("β-Carotene") == normalize("beta carotene")
    assert normalize("对乙酰氨基酚") == "对乙酰氨基酚"
    assert normalize("(+)-warfarin") != normalize("(-)-warfarin") != normalize("warfarin")
    assert normalize("1,2-diol") != normalize("12-diol")
    assert loose("5'-x") != loose("5-x")


def test_cas_check_digit():
    assert is_valid_cas("103-90-2") and is_valid_cas("15663-27-1")
    assert not is_valid_cas("103-90-3") and not is_valid_cas("2020-12-16")


def test_wikidata_fill_rules():
    small = "Small molecule"
    unkeyed = {"A": small, "B": small, "C": small, "D": "Protein", "E": small, "F": small}
    wd = {"A": {"k1"}, "B": {"k2", "k3"}, "C": {"k4"}, "D": {"k5"}, "E": {"k4"}, "F": {"used"}}
    assert wikidata_fills(unkeyed, set(), wd, {"used"}) == {"A": "k1"}
    assert wikidata_fills(unkeyed, {"A"}, wd, {"used"}) == {}


def test_reload_is_idempotent(r):
    if r.snapshot_id != SID:
        pytest.skip("fixture only")
    q = """SELECT c.inchikey, c.parent_inchikey, s.term_norm, s.term_raw, s.source_db, s.is_cas
           FROM compound c JOIN synonym s ON s.compound_id = c.id
           WHERE c.snapshot_id = %s ORDER BY 1, 5, 4"""
    before = r.conn.execute(q, (SID,)).fetchall()
    load_compounds(r.conn, SID, RAW)
    assert before and before == r.conn.execute(q, (SID,)).fetchall()
