#!/usr/bin/env python3
"""把几个分子打包成一个能单独打开的 HTML：不需要数据库，也不需要本地服务。

用法：python3 tools/build_static.py --snapshot-id ID --out web/static.html [分子 ...]

页面逻辑与线上版完全相同（同一份 app.js），差别只是查询走打包进来的数据。
打包范围之外的查询如实显示「静态版只收录了这几个分子」，不假装查不到。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from web.server import lookup  # noqa: E402

MAX_EXTRA = 60_000  # 顺带打包的代谢物切片上限（字节）

DEFAULT = [
    "对乙酰氨基酚",
    "华法林",
    "他克莫司",
    "二甲双胍",
    "顺铂",
    "氯吡格雷",
    "秋水仙碱",
    "咖啡因",
    "雌二醇",
    "乙醇",
    "阿司匹林",
    "庆大霉素",
]


def build(conn, sid: str, queries: list[str], slices: Path) -> dict:
    """返回 {查询词: 解析结果}，以及用到的切片。"""
    resolve: dict[str, dict] = {}
    keep: dict[str, dict] = {}
    for q in queries:
        got = lookup(conn, sid, q, slices)
        resolve[q.strip().lower()] = got
        res = got["resolution"]
        # 同一个分子的其他写法也能查到：英文名、ChEMBL 编号、InChIKey
        for alias in (res.get("compound") or {}).get("name_en", ""), res.get("data_inchikey"):
            if alias:
                resolve.setdefault(alias.strip().lower(), got)
        if record := (res.get("compound") or {}).get("source_record_id"):
            resolve.setdefault(record.lower(), got)
        # 常用别名也能查：只取策展来源与 Wikidata 的名称与 CAS，不含 PubChem 的海量同义词
        for (term,) in conn.execute(
            """SELECT DISTINCT s.term_raw FROM synonym s JOIN compound c ON c.id = s.compound_id
               WHERE c.snapshot_id = %s AND c.inchikey = %s
                 AND s.source_db IN ('chembl', 'wikidata') ORDER BY 1""",
            (sid, (res.get("compound") or {}).get("inchikey", "")),
        ):
            resolve.setdefault(term.strip().lower(), got)
        if got["has_slice"]:
            key = res["data_inchikey"]
            keep[key] = json.loads((slices / sid / f"{key}.json").read_text(encoding="utf-8"))
        # 代谢物也能点进去看，但水、氧气这类参与成百上千步反应，切片太大，离线版装不下
        for node in keep.get(res.get("data_inchikey") or "", {}).get("nodes", []):
            other = node["id"]
            path = slices / sid / f"{other}.json"
            if node["kind"] != "metabolite" or other in keep or not path.exists():
                continue
            if path.stat().st_size > MAX_EXTRA:
                continue
            keep[other] = json.loads(path.read_text(encoding="utf-8"))
            got2 = lookup(conn, sid, other, slices)
            resolve.setdefault(other.lower(), got2)
            name = (node.get("en") or "").strip().lower()
            if name:
                resolve.setdefault(name, got2)
    return {"resolve": resolve, "slices": keep}


ABOUT = (
    "MolTrace 的离线版：输入一个分子，看它在人体内已被策展的代谢与药效学通路。"
    "左侧是人体器官图，中间是分子、反应与靶点，右侧是标识符、器官定位与文献出处。"
    "内容全部来自公共数据库的策展记录，不做任何预测；查不到就显示无数据并说明原因。"
    "也可以叫它分子通路图谱或药物代谢通路浏览器。"
)


def render() -> str:
    """页面与线上版同一份代码，只是数据改从同目录的 data.json 读。"""
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "</title>" in page
    page = page.replace("</title>", f'</title>\n<meta name="claude:search" content="{ABOUT}">', 1)
    head = '<script>window.STATIC_URL = "data.json";</script>\n'
    return page.replace('<script src="app.js"></script>', head + "<script>\n" + app + "\n</script>")


def main() -> int:
    p = argparse.ArgumentParser(prog="python3 tools/build_static.py")
    p.add_argument("--snapshot-id", required=True)
    p.add_argument("--dsn", default=os.environ.get("MOLTRACE_DSN", "dbname=moltrace"))
    p.add_argument("--out", type=Path, required=True, help="输出目录")
    p.add_argument("--slices", type=Path, default=ROOT / "data" / "slices")
    p.add_argument("query", nargs="*", default=DEFAULT)
    args = p.parse_args()
    queries = args.query or DEFAULT
    with psycopg.connect(args.dsn) as conn:
        conn.read_only = True
        data = build(conn, args.snapshot_id, queries, args.slices)
    assets = ROOT / "web" / "assets"
    payload = {
        "meta": {"snapshot_version": args.snapshot_id},
        "organs": json.loads((assets / "organs.json").read_text(encoding="utf-8")),
        "tops": json.loads((assets / "pathways.json").read_text(encoding="utf-8")),
        "listed": queries,
        **data,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "data.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    (args.out / "index.html").write_text(render(), encoding="utf-8")
    sizes = {x.name: f"{x.stat().st_size:,}" for x in sorted(args.out.iterdir())}
    print(f"{args.out}：{len(data['slices'])} 份切片，{len(data['resolve'])} 个查询词，{sizes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
