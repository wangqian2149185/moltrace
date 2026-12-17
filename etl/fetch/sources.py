"""各源的 fetch。每个函数：下载 → 校验 → 落盘到自己的目录，返回 manifest。

只取官方批量文件或官方允许的 REST，不写爬虫（见 CLAUDE.md §5）。
大包的"提取"只做行/列筛选，不改值、不做标识符映射；映射属于 normalize。
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import re
import shutil
import tarfile
import time
import zipfile
from pathlib import Path

import httpx

from etl.fetch.common import (
    TIMEOUT,
    USER_AGENT,
    FetchError,
    discard,
    download,
    get_text,
    utcnow,
    verify_manifest,
    write_manifest,
)
from etl.fetch.mysqldump import iter_tables

# 版本钉死。升级版本 = 改这里 + 新的 snapshot id
CHEMBL_RELEASE = "37"
UNIPROT_RELEASE = "2026_04"
ANATOMOGRAM_VERSION = "2.4.0"

CHEMBL_BASE = (
    f"https://ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/releases/chembl_{CHEMBL_RELEASE}"
)
UNICHEM_BASE = "https://ftp.ebi.ac.uk/pub/databases/chembl/UniChem/data/wholeSourceMapping/src_id1"
UNICHEM_CHEMBL_PUBCHEM = f"{UNICHEM_BASE}/src1src22.txt.gz"
UNICHEM_CHEMBL_CHEBI = f"{UNICHEM_BASE}/src1src7.txt.gz"  # Reactome 的小分子用 ChEBI
PUBCHEM_SYNONYM = "https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Extras/CID-Synonym-filtered.gz"

# 原始包提取后即删除，之后再补表就得重新下载，所以连同 M2 会用到的小表一并保留
CHEMBL_TABLES = {
    "version",
    # 分子与解析
    "molecule_dictionary",
    "compound_structures",
    "molecule_synonyms",
    "molecule_hierarchy",
    "biotherapeutics",
    # 机制与靶点
    "drug_mechanism",
    "mechanism_refs",
    "action_type",
    "target_dictionary",
    "target_type",
    "target_components",
    "component_sequences",
    "component_synonyms",
    "binding_sites",
    "site_components",
    "variant_sequences",
    "component_class",
    "protein_classification",
    # 代谢、适应症、警示、ATC
    "metabolism",
    "metabolism_refs",
    "drug_indication",
    "indication_refs",
    "drug_warning",
    "warning_refs",
    "atc_classification",
    "molecule_atc_classification",
}
# 分子坐标块：体量极大，SMILES/InChI 已足够还原结构
CHEMBL_DROP_COLUMNS = {"compound_structures": {"molfile"}}


def open_gz_out(path: Path):
    """mtime=0、不写文件名，保证相同内容得到逐字节相同的 gzip。"""
    raw = path.open("wb")
    gz = gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw, mtime=0)
    text = io.TextIOWrapper(io.BufferedWriter(gz, 1 << 20), encoding="utf-8", newline="\n")
    return raw, gz, text


class JsonlGz:
    def __init__(self, path: Path):
        self.raw, self.gz, self.f = open_gz_out(path)
        self.rows = 0

    def write(self, obj) -> None:
        self.f.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")

    def close(self) -> None:
        self.f.close()
        self.gz.close()
        self.raw.close()


def extract_chembl(lines, out_dir: Path) -> dict[str, int]:
    """每张表一个 <表名>.jsonl.gz：首行为列名数组，其后每行一个值数组。返回各表行数。"""
    out: dict[str, JsonlGz] = {}
    keep: dict[str, list[int]] = {}
    try:
        for name, cols, rows in iter_tables(lines, CHEMBL_TABLES):
            if name not in out:
                drop = CHEMBL_DROP_COLUMNS.get(name, set())
                if missing := drop - set(cols):
                    raise FetchError(f"chembl {name}: columns {missing} not found")
                keep[name] = [i for i, c in enumerate(cols) if c not in drop]
                out[name] = JsonlGz(out_dir / f"{name}.jsonl.gz")
                out[name].write([cols[i] for i in keep[name]])
            w, idx = out[name], keep[name]
            for row in rows:
                w.write([row[i] for i in idx])
                w.rows += 1
    finally:
        for w in out.values():
            w.close()
    if missing := CHEMBL_TABLES - set(out):
        raise FetchError(f"chembl dump lacks tables: {sorted(missing)}")
    counts = {n: w.rows for n, w in sorted(out.items())}
    return counts


def fetch_chembl(d: Path, root: Path) -> dict:
    name = f"chembl_{CHEMBL_RELEASE}_mysql.tar.gz"
    sums = dict(
        reversed(line.split())
        for line in get_text(f"{CHEMBL_BASE}/checksums.txt").splitlines()[1:]
        if line.strip()
    )
    upstream = [download(f"{CHEMBL_BASE}/{f}", d / f) for f in ("LICENSE", "REQUIRED.ATTRIBUTION")]
    pack = d / name
    upstream.append(download(f"{CHEMBL_BASE}/{name}", pack, ("sha256", sums[name])))
    counts = None
    with tarfile.open(pack, "r|gz") as tar:
        for member in tar:
            if member.name.endswith(".dmp"):
                counts = extract_chembl(tar.extractfile(member), d)
    if counts is None:
        raise FetchError("chembl: no .dmp in archive")
    if empty := [t for t, n in counts.items() if n == 0]:
        print(f"chembl: tables with 0 rows: {empty}")
    discard(pack)
    return write_manifest(d, CHEMBL_RELEASE, upstream, {"row_counts": counts})


def fetch_unichem(d: Path, root: Path) -> dict:
    infos = [
        download(UNICHEM_CHEMBL_PUBCHEM, d / "src1src22.txt.gz"),
        download(UNICHEM_CHEMBL_CHEBI, d / "src1src7.txt.gz"),
    ]
    return write_manifest(d, infos[0]["last_modified"], infos)


def read_unichem_cids(path: Path) -> set[bytes]:
    with gzip.open(path, "rb") as f:
        header = f.readline()
        if not header.startswith(b"From src:'1'\tTo src:'22'"):
            raise FetchError(f"unichem: unexpected header {header!r}")
        return {line.rstrip(b"\r\n").split(b"\t")[1] for line in f}


def filter_synonyms(src, cids: set[bytes], out: Path) -> dict[str, int]:
    """只保留 CID 在 ChEMBL 映射内的行，行内容原样。"""
    total = kept = 0
    seen: set[bytes] = set()
    with (
        out.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw, mtime=0) as gz,
    ):
        for line in src:
            total += 1
            cid = line.split(b"\t", 1)[0]
            if cid in cids:
                gz.write(line)
                kept += 1
                seen.add(cid)
    return {
        "rows_upstream": total,
        "rows_kept": kept,
        "cids_wanted": len(cids),
        "cids_with_synonyms": len(seen),
    }


def fetch_pubchem(d: Path, root: Path) -> dict:
    if verify_manifest(root / "unichem") is None:
        raise FetchError("pubchem: requires unichem to be fetched first")
    cids = read_unichem_cids(root / "unichem" / "src1src22.txt.gz")
    md5 = get_text(PUBCHEM_SYNONYM + ".md5").split()[0]
    pack = d / "CID-Synonym-filtered.gz"
    info = download(PUBCHEM_SYNONYM, pack, ("md5", md5))
    with gzip.open(pack, "rb") as f:
        stats = filter_synonyms(f, cids, d / "CID-Synonym-filtered.chembl-subset.gz")
    discard(pack)
    return write_manifest(d, info["last_modified"], [info], {"filter": stats})


UNIPROT_QUERY = {
    "query": "organism_id:9606 AND reviewed:true",
    "fields": "accession,id,gene_names,protein_name,organism_name,cc_subcellular_location,"
    "go_c,xref_pdb,xref_hgnc,xref_ensembl",
    "format": "json",
}


def fetch_uniprot(d: Path, root: Path) -> dict:
    """search 端点按游标分页；按 accession 排序落盘，每行一个条目，内容原样。"""
    url, params = "https://rest.uniprot.org/uniprotkb/search", {**UNIPROT_QUERY, "size": "500"}
    entries: dict[str, dict] = {}
    total = None
    transport = httpx.HTTPTransport(retries=3)
    with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=True) as c:
        first = None
        while url:
            r = c.get(url, params=params)
            r.raise_for_status()
            first = first or str(r.url)
            release = r.headers["x-uniprot-release"]
            if release != UNIPROT_RELEASE:
                raise FetchError(
                    f"uniprot: server is at {release}, snapshot pins {UNIPROT_RELEASE}"
                )
            total = int(r.headers["x-total-results"])
            for e in r.json()["results"]:
                entries[e["primaryAccession"]] = e
            url, params = r.links.get("next", {}).get("url"), None
    if len(entries) != total:
        raise FetchError(f"uniprot: got {len(entries)} entries, server reports {total}")
    out = d / "human_reviewed.jsonl.gz"
    w = JsonlGz(out)
    for acc in sorted(entries):
        w.write(entries[acc])
    w.close()
    info = {
        "url": first,
        "bytes": None,
        "sha256": None,
        "last_modified": None,
        "upstream_checksum": None,
        "fetched_at": utcnow(),
    }
    return write_manifest(d, UNIPROT_RELEASE, [info], {"entries": total})


def _fetch_obo(d: Path, url: str, filename: str) -> dict:
    info = download(url, d / filename)
    with (d / filename).open(encoding="utf-8") as f:
        head = f.read(4096)
    m = re.search(r"^data-version: (.+)$", head, re.M)
    if not head.startswith("format-version:") or not m:
        raise FetchError(f"{url}: not an OBO file with data-version")
    return write_manifest(d, m[1].strip(), [info])


def fetch_uberon(d: Path, root: Path) -> dict:
    return _fetch_obo(d, "https://purl.obolibrary.org/obo/uberon.obo", "uberon.obo")


def fetch_go(d: Path, root: Path) -> dict:
    # purl.obolibrary.org/obo/go-basic.obo 于 2026-12-16 实测重定向到 404，改用 GO 官方发布站
    return _fetch_obo(d, "https://current.geneontology.org/ontology/go-basic.obo", "go-basic.obo")


def fetch_anatomogram(d: Path, root: Path) -> dict:
    pkg = "@ebi-gene-expression-group/anatomogram"
    meta = json.loads(
        get_text(f"https://registry.npmjs.org/{pkg.replace('/', '%2f')}/{ANATOMOGRAM_VERSION}")
    )
    algo, b64 = meta["dist"]["integrity"].split("-", 1)
    digest = base64.b64decode(b64).hex()
    info = download(
        meta["dist"]["tarball"], d / f"anatomogram-{ANATOMOGRAM_VERSION}.tgz", (algo, digest)
    )
    return write_manifest(d, ANATOMOGRAM_VERSION, [info])


WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
WIKIDATA_BATCH = 500
# Wikimedia 拒绝未声明身份的客户端；用通用名称，不附个人或项目联系方式
WIKIDATA_UA = "offline-snapshot-etl/1.0 (sequential low-rate batch script; python-httpx)"


def _sparql(c: httpx.Client, query: str) -> list[dict[str, str]]:
    """只收 JSON：服务端超时时仍返回 200，但正文被截断并附上异常栈，JSON 解析会失败而非静默丢行。"""
    for attempt in range(6):
        r = c.post(WIKIDATA_SPARQL, data={"query": query}, headers={"Accept": "application/json"})
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(int(r.headers.get("retry-after", 15 * 2**attempt)))
            continue
        r.raise_for_status()
        try:
            rows = r.json()["results"]["bindings"]
        except ValueError:
            time.sleep(15 * 2**attempt)
            continue
        return [{k: v["value"] for k, v in row.items()} for row in rows]
    raise FetchError("wikidata: query kept failing or timing out")


def fetch_wikidata(d: Path, root: Path) -> dict:
    """仅用于名称解析与补缺失的 InChIKey（见 DECISIONS.md），只取带 ChEMBL ID 的条目。"""
    base = "SELECT DISTINCT ?i {v} WHERE {{ ?i wdt:P592 ?chembl; wdt:P235 ?inchikey{more} }}"
    headers = {"User-Agent": WIKIDATA_UA}
    with httpx.Client(timeout=httpx.Timeout(90.0), headers=headers) as c:
        ids = _sparql(c, base.format(v="?chembl ?inchikey", more=""))
        cas = _sparql(c, base.format(v="?cas", more="; wdt:P231 ?cas"))
        items = sorted({r["i"].rsplit("/", 1)[1] for r in ids})
        names = []
        for n in range(0, len(items), WIKIDATA_BATCH):
            values = " ".join(f"wd:{q}" for q in items[n : n + WIKIDATA_BATCH])
            names += _sparql(
                c,
                f"SELECT DISTINCT ?i ?name WHERE {{ VALUES ?i {{ {values} }} "
                "?i (rdfs:label|skos:altLabel) ?l. "
                'FILTER(STRSTARTS(LANG(?l), "zh")) BIND(STR(?l) AS ?name) }',
            )
            time.sleep(0.5)
    tables = {
        "ids": (ids, ("chembl", "inchikey")),
        "cas": (cas, ("cas",)),
        "names_zh": (names, ("name",)),
    }
    counts = {}
    for table, (rows, fields) in tables.items():
        w = JsonlGz(d / f"{table}.jsonl.gz")
        w.write(["item", *fields])
        for row in sorted({(r["i"].rsplit("/", 1)[1], *(r[f] for f in fields)) for r in rows}):
            w.write(row)
            w.rows += 1
        w.close()
        counts[table] = w.rows
    now = utcnow()
    info = {
        "url": WIKIDATA_SPARQL,
        "bytes": None,
        "sha256": None,
        "last_modified": None,
        "upstream_checksum": None,
        "fetched_at": now,
    }
    return write_manifest(d, now[:10], [info], {"row_counts": counts})


# 顺序有意义：pubchem 的筛选依赖 unichem
# ClinPGx（原 PharmGKB）。许可 CC BY-SA 4.0 + 不得出售，随包附 LICENSE.txt，见 DATA_SOURCES.md
PHARMGKB_BASE = "https://api.clinpgx.org/v1/download/file/data"
PHARMGKB_FILES = (
    "pathways-tsv",  # 286 条通路，每步带 PMID，但只有名称
    "pathways-biopax",  # 129 条通路，带 GO 亚细胞定位
    "genes",  # PA 基因 ID → UniProt / HGNC
    "drugs",  # PA 药物 ID → InChI
    "chemicals",  # 同上，非药物化合物
)


def fetch_pharmgkb(d: Path, root: Path) -> dict:
    """下载官方批量包并原样落盘。版本取包内的构建日期，各包须一致。"""
    infos, versions = [], set()
    for name in PHARMGKB_FILES:
        info = download(f"{PHARMGKB_BASE}/{name}.zip", d / f"{name}.zip")
        infos.append(info)
        with zipfile.ZipFile(d / f"{name}.zip") as z:
            created = [n for n in z.namelist() if n.startswith("CREATED_")]
            if len(created) != 1:
                raise FetchError(f"{name}.zip: expected one CREATED_* file, found {created}")
            versions.add(created[0].removeprefix("CREATED_").removesuffix(".txt"))
            if "LICENSE.txt" not in z.namelist():
                raise FetchError(f"{name}.zip: no LICENSE.txt; licence must ship with the data")
    if len(versions) != 1:
        raise FetchError(f"pharmgkb: packages built on different dates: {sorted(versions)}")
    return write_manifest(d, versions.pop(), infos)


# Reactome。数据 CC0（许可页 2026-12-17 核实）。只用主库，绝不碰 FI Network（含授权 KEGG 注释）
REACTOME_BASE = "https://reactome.org/download/current"
REACTOME_TSVS = (
    "ReactomePathways.txt",  # 通路 ID、名称、物种
    "ReactomePathwaysRelation.txt",  # 通路层级
    "ReactionPMIDS.txt",  # 反应 stId → PMID，用于与 BioPAX 的文献互校
)
REACTOME_SPECIES = "Homo_sapiens.owl"


def fetch_reactome(d: Path, root: Path) -> dict:
    """BioPAX Level 3 全量包里只留人类那一份，其余物种不解压。"""
    infos = [download(f"{REACTOME_BASE}/{name}", d / name) for name in REACTOME_TSVS]
    archive = d / "biopax.zip"
    infos.append(download(f"{REACTOME_BASE}/biopax.zip", archive))
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if Path(n).name == REACTOME_SPECIES]
        if len(names) != 1:
            raise FetchError(f"biopax.zip: expected one '{REACTOME_SPECIES}', found {names}")
        raw, gz, _text = open_gz_out(d / "homo_sapiens.owl.gz")
        try:
            with z.open(names[0]) as src:
                shutil.copyfileobj(src, gz, 1 << 20)
        finally:
            gz.close()
            raw.close()
    discard(archive)
    return write_manifest(d, _reactome_release(), infos)


def _reactome_release() -> str:
    """版本号取自内容服务的 version 端点：它只返回一个数字，不是在抓网页。"""
    r = httpx.get(
        "https://reactome.org/ContentService/data/database/version",
        timeout=TIMEOUT,
        headers={"User-Agent": USER_AGENT},
    )
    r.raise_for_status()
    return r.text.strip()


# AOP-Wiki。许可逐条 AOP 判断（见 DATA_SOURCES.md §4）：导入时只收 BY-SA 与 Open for adoption。
# 用季度存档而不是每晚导出，版本固定才能复现。
AOPWIKI_RELEASE = "2026-10-01"
AOPWIKI_URL = f"https://aopwiki.org/downloads/aop-wiki-xml-{AOPWIKI_RELEASE}.gz"


def fetch_aopwiki(d: Path, root: Path) -> dict:
    """季度存档是一个 gz 的 XML，原样落盘，不解压。"""
    info = download(AOPWIKI_URL, d / "aop-wiki.xml.gz")
    with gzip.open(d / "aop-wiki.xml.gz", "rb") as fh:
        head = fh.read(4096).decode("utf-8", "replace")
    if "aop-xml" not in head:
        raise FetchError("aop-wiki.xml.gz: not the AOP-Wiki XML export")
    return write_manifest(d, AOPWIKI_RELEASE, [info])


FETCHERS = {
    "unichem": fetch_unichem,
    "pubchem": fetch_pubchem,
    "uniprot": fetch_uniprot,
    "uberon": fetch_uberon,
    "go": fetch_go,
    "anatomogram": fetch_anatomogram,
    "chembl": fetch_chembl,
    "wikidata": fetch_wikidata,
    "pharmgkb": fetch_pharmgkb,
    "reactome": fetch_reactome,
    "aopwiki": fetch_aopwiki,
}


def fetch_source(name: str, root: Path) -> tuple[dict, bool]:
    """返回 (manifest, 是否本次新下载)。已完成且校验通过则跳过。"""
    d = root / name
    if (m := verify_manifest(d)) is not None:
        return m, False
    d.mkdir(parents=True, exist_ok=True)
    return FETCHERS[name](d, root), True
