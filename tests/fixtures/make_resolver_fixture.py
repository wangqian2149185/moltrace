"""从完整快照截取解析层与机制层测试样本（真实记录，内容原样）。

用法：python tests/fixtures/make_resolver_fixture.py data/raw/<snapshot_id>
"""

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from etl.fetch.sources import JsonlGz  # noqa: E402
from etl.normalize.compounds import read_table  # noqa: E402

SEEDS = {
    "CHEMBL112", "CHEMBL1464", "CHEMBL269732", "CHEMBL1431", "CHEMBL11359", "CHEMBL1771",
    "CHEMBL107",  # 黄金集
    "CHEMBL6329",  # 黄金集第 8 个：有结构、无机制记录的冷门化合物
    "CHEMBL545",  # 乙醇：CCO 既可能是名称也是 SMILES
    "CHEMBL1386",  # 反铂：与顺铂 InChIKey 相同
    "CHEMBL414804",  # 奥沙利铂：Wikidata 有两个键，不得补
    "CHEMBL1201580",  # 阿达木单抗：有记录、无 InChIKey
    "CHEMBL6067485",  # 庆大霉素（混合物，无键）
    "CHEMBL329592",  # PubChem 把"gentamicin"挂在这个单一组分上
}  # fmt: skip


FIXTURE = Path(__file__).parent / "resolver"


def main(raw: Path, out: Path) -> None:
    c = raw / "chembl"
    ids = {r["chembl_id"]: r["molregno"] for r in read_table(c / "molecule_dictionary.jsonl.gz")}
    seeds = {ids[s] for s in SEEDS}
    family = {
        r["molregno"]
        for r in read_table(c / "molecule_hierarchy.jsonl.gz")
        if r["parent_molregno"] in seeds
    }
    regs = seeds | family
    chembl_ids = {k for k, m in ids.items() if m in regs}

    def subset(rel: str, keep) -> None:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        w = JsonlGz(path)
        for i, row in enumerate(read_table(raw / rel)):
            if i == 0:
                w.write(list(row))
            if keep(row):
                w.write(list(row.values()))
        w.close()

    def lines(rel: str, keep, header: bool) -> None:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with (
            gzip.open(raw / rel, "rb") as src,
            path.open("wb") as f,
            gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz,
        ):
            if header:
                gz.write(next(src))
            for line in src:
                if keep(line.decode().rstrip("\n").split("\t")):
                    gz.write(line)

    tables = ("molecule_dictionary", "compound_structures", "molecule_hierarchy")
    for t in (*tables, "molecule_synonyms"):
        subset(f"chembl/{t}.jsonl.gz", lambda r: r["molregno"] in regs)
    mechanisms(raw, regs, subset, lines)
    cids: set[str] = set()

    def keep_map(p: list[str]) -> bool:
        if p[0] in chembl_ids:
            cids.add(p[1])
            return True
        return False

    lines("unichem/src1src22.txt.gz", keep_map, header=True)
    lines("pubchem/CID-Synonym-filtered.chembl-subset.gz", lambda p: p[0] in cids, header=False)
    items = {
        r["item"] for r in read_table(raw / "wikidata/ids.jsonl.gz") if r["chembl"] in chembl_ids
    }
    for t in ("ids", "cas", "names_zh"):
        subset(f"wikidata/{t}.jsonl.gz", lambda r: r["item"] in items)
    print(json.dumps({"molecules": len(regs), "cids": len(cids), "wikidata_items": len(items)}))


def mechanisms(raw: Path, regs: set[str], subset, lines) -> None:
    """T3：样本分子的机制，及其靶点、成员蛋白。"""

    def rows(table: str, field: str, values: set[str]) -> list[dict]:
        return [r for r in read_table(raw / f"chembl/{table}.jsonl.gz") if r[field] in values]

    mechs = rows("drug_mechanism", "molregno", regs)
    tids = {m["tid"] for m in mechs if m["tid"]}
    comp_ids = {r["component_id"] for r in rows("target_components", "tid", tids)}
    accessions = {r["accession"] for r in rows("component_sequences", "component_id", comp_ids)}
    # T4 验收：CYP2E1（定位全部依据同源蛋白）、UGT1A1 与 UGT1A6（无 PDB）
    accessions |= {"P05181", "P22309", "P19224"}
    for table, field, values in (
        ("drug_mechanism", "molregno", regs),
        ("mechanism_refs", "mec_id", {m["mec_id"] for m in mechs}),
        ("target_dictionary", "tid", tids),
        ("target_components", "tid", tids),
        ("component_sequences", "component_id", comp_ids),
        ("variant_sequences", "variant_id", {m["variant_id"] for m in mechs}),
    ):
        subset(f"chembl/{table}.jsonl.gz", lambda r, f=field, v=values: r[f] in v)
    lines(
        "uniprot/human_reviewed.jsonl.gz",
        lambda p: json.loads("\t".join(p))["primaryAccession"] in accessions,
        header=False,
    )
    version = json.loads((raw / "uniprot/manifest.json").read_text())["version"]
    (FIXTURE / "uniprot/manifest.json").write_text(json.dumps({"version": version}) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), FIXTURE)
