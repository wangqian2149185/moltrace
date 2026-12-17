"""本地服务：静态网页、分子切片，以及 /api/resolve（调用本机数据库里的解析器）。

用法：python -m web.server [--port 8000] [--snapshot-id ID] [--host 0.0.0.0]
默认只监听本机。--host 0.0.0.0 让同一网络的其他设备也能访问，公共 Wi-Fi 下不要这么用。
只提供下面列出的目录，不暴露仓库其他文件。运行时不访问任何外部数据库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
from contextlib import suppress
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg
from psycopg.rows import dict_row

from resolver.resolve import Resolver

ROOT = Path(__file__).resolve().parents[1]
SLICES = ROOT / "data" / "slices"
PUBLIC = re.compile(
    r"/(web/(index\.html|app\.js|assets/[\w.-]+)|prototype/(index\.html|organs\.json)"
    r"|data/slices/\w[\w.-]*/[A-Z-]+\.json)"
)


def current_snapshot(dsn: str) -> str:
    """有多个快照时取建得最晚的那个，不按名字排。"""
    found = [p.name for p in SLICES.glob("*") if p.is_dir() and p.suffix != ".partial"]
    if not found:
        raise SystemExit("data/slices/ 下没有切片，先跑一次 etl/run_snapshot.py")
    if len(found) == 1:
        return found[0]
    try:
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            row = conn.execute(
                "SELECT id FROM snapshot WHERE id = ANY(%s) ORDER BY built_at DESC LIMIT 1",
                (sorted(found),),
            ).fetchone()
    except psycopg.Error as e:
        raise SystemExit(f"需要用 --snapshot-id 指定快照：{e}") from e
    if not row:
        raise SystemExit(f"需要用 --snapshot-id 指定快照；data/slices/ 下现有：{sorted(found)}")
    return row[0]


def lookup(conn, snapshot_id: str, query: str, slices: Path = SLICES) -> dict:
    """解析结果；解析成功时附上是否有切片，没有切片则附上来源库记录的原因。"""
    res = Resolver(conn, snapshot_id).resolve(query)
    out = {"resolution": res.model_dump(), "has_slice": False, "gaps": []}
    if res.status == "resolved":
        key = res.data_inchikey
        out["has_slice"] = (slices / snapshot_id / f"{key}.json").is_file()
        if not out["has_slice"]:
            out["gaps"] = (
                conn.cursor(row_factory=dict_row)
                .execute(
                    """SELECT reason, source_db, source_record_id, target_id, target_name,
                              target_type, target_organism, description, member
                       FROM mechanism_gap WHERE snapshot_id = %s AND inchikey = %s
                       ORDER BY source_record_id, member""",
                    (snapshot_id, key),
                )
                .fetchall()
            )
    return out


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, dsn: str, snapshot_id: str, **kwargs):
        self.dsn, self.snapshot_id = dsn, snapshot_id
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            self.send_response(302)
            self.send_header("Location", "/web/index.html")
            self.end_headers()
        elif url.path == "/api/meta":
            self._json(200, {"snapshot_version": self.snapshot_id})
        elif url.path == "/api/resolve":
            query = parse_qs(url.query, keep_blank_values=True).get("q", [""])[0]
            try:
                with psycopg.connect(self.dsn, connect_timeout=5) as conn:
                    conn.read_only = True
                    body = lookup(conn, self.snapshot_id, query)
            except psycopg.Error as e:
                self.log_error("resolve failed: %s", e)
                self._json(503, {"error": "database_unavailable"})
                return
            self._json(200, body)
        elif PUBLIC.fullmatch(unquote(url.path)):
            super().do_GET()
        else:
            self.send_error(404)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m web.server")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1", help="默认只监听本机；0.0.0.0 表示同一网络可访问")
    p.add_argument("--snapshot-id")
    p.add_argument("--dsn", default=os.environ.get("MOLTRACE_DSN", "dbname=moltrace"))
    args = p.parse_args()
    sid = args.snapshot_id or current_snapshot(args.dsn)
    handler = partial(Handler, dsn=args.dsn, snapshot_id=sid)
    with ThreadingHTTPServer((args.host, args.port), handler) as server:
        print(f"MolTrace: http://localhost:{args.port}/web/index.html  ({sid})", flush=True)
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            print(
                f"注意：正在监听 {args.host}，同一网络的其他设备都能访问本页与分子解析接口。"
                f"公共网络下请改回默认的 127.0.0.1",
                flush=True,
            )
        with suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
