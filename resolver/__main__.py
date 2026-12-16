"""python -m resolver --snapshot-id ID 查询词 [查询词 ...]"""

import argparse
import os

import psycopg

from resolver.resolve import Resolver

p = argparse.ArgumentParser(prog="python -m resolver")
p.add_argument("--snapshot-id", required=True)
p.add_argument("--dsn", default=os.environ.get("MOLTRACE_DSN", "dbname=moltrace"))
p.add_argument("query", nargs="+")
args = p.parse_args()
with psycopg.connect(args.dsn) as conn:
    r = Resolver(conn, args.snapshot_id)
    for q in args.query:
        print(r.resolve(q).model_dump_json(indent=2, exclude_defaults=True))
