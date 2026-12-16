import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from etl import run_snapshot  # noqa: E402


def test_dry_run_marks_all_sources_unfetched_not_absent():
    ctx = run_snapshot.RunContext("t", True, Path("."), Path("."))
    run_snapshot.stage_fetch(ctx)
    assert set(ctx.source_versions) == set(run_snapshot.M1_SOURCES)
    assert all(v is None for v in ctx.source_versions.values())


def test_requires_snapshot_id_without_dry_run(capsys):
    assert run_snapshot.main(["--dsn", "dbname=unused"]) == 2


@pytest.mark.skipif(not os.environ.get("MOLTRACE_TEST_DSN"), reason="MOLTRACE_TEST_DSN not set")
def test_dry_run_writes_snapshot_idempotently():
    import psycopg

    dsn = os.environ["MOLTRACE_TEST_DSN"]
    sid = "pytest-dry-run"
    with psycopg.connect(dsn) as c:
        c.execute("DELETE FROM snapshot WHERE id = %s", (sid,))
    assert run_snapshot.main(["--dry-run", "--snapshot-id", sid, "--dsn", dsn]) == 0
    assert run_snapshot.main(["--dry-run", "--snapshot-id", sid, "--dsn", dsn]) == 0
    with psycopg.connect(dsn) as c:
        rows = c.execute("SELECT source_versions FROM snapshot WHERE id = %s", (sid,)).fetchall()
        c.execute("DELETE FROM snapshot WHERE id = %s", (sid,))
    assert len(rows) == 1
    assert rows[0][0] == {s: None for s in run_snapshot.M1_SOURCES}
