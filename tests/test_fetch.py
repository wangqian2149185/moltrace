import gzip
import http.server
import json
import threading

import pytest

from etl.fetch import common, sources
from etl.fetch.mysqldump import DumpError, iter_tables

DUMP = rb"""DROP TABLE IF EXISTS `skipme`;
CREATE TABLE `skipme` (
  `x` int(11) NOT NULL,
  PRIMARY KEY (`x`)
) ENGINE=InnoDB;
INSERT INTO `skipme` VALUES (1),(2);
CREATE TABLE `t` (
  `id` int(11) NOT NULL COMMENT 'a (tricky), comment',
  `name` varchar(9) DEFAULT NULL,
  `val` decimal(9,2) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `k` (`name`)
) ENGINE=InnoDB;
INSERT INTO `t` VALUES (1,'it\'s (a), \\ \n\"q\"',-1.50),(2,NULL,NULL);
INSERT INTO `t` VALUES (3,'','1e-5'),(4,'a''b@BETA@',0);
""".replace(b"@BETA@", "β".encode())


def parse(data, wanted=frozenset({"t"})):
    cols, rows = {}, []
    for name, c, it in iter_tables(data.splitlines(keepends=True), set(wanted)):
        cols[name] = c
        rows += [(name, r) for r in it]
    return cols, rows


def test_dump_values_kept_exactly():
    cols, rows = parse(DUMP)
    assert cols == {"t": ["id", "name", "val"]}
    assert [r for _, r in rows] == [
        ["1", 'it\'s (a), \\ \n"q"', "-1.50"],
        ["2", None, None],
        ["3", "", "1e-5"],
        ["4", "a'bβ", "0"],
    ]


@pytest.mark.parametrize("bad", [b"(1,'a')", b"(1,'a',2,3)", b"(1,'a',2", b"(1,_binary 'a',2)"])
def test_dump_malformed_rows_raise(bad):
    data = DUMP.split(b"INSERT INTO `t`")[0] + b"INSERT INTO `t` VALUES " + bad + b";\n"
    with pytest.raises(DumpError):
        parse(data)


def test_synonym_filter_keeps_lines_verbatim(tmp_path):
    out = tmp_path / "s.gz"
    src = [b"1\tfoo\n", b"1983\tParacetamol\n", b"1983\t103-90-2\n", b"19830\tbar\n"]
    stats = sources.filter_synonyms(src, {b"1983", b"7"}, out)
    assert gzip.decompress(out.read_bytes()) == b"1983\tParacetamol\n1983\t103-90-2\n"
    assert stats == {"rows_upstream": 4, "rows_kept": 2, "cids_wanted": 2, "cids_with_synonyms": 1}


BODY = bytes(range(256)) * 400


@pytest.fixture
def server():
    """首次请求只发一半就断开，之后支持 Range。"""
    state = {"requests": []}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            state["requests"].append(rng)
            start = int(rng[6:-1]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("ETag", '"v1"')
            self.send_header("Content-Length", str(len(BODY) - start))
            self.end_headers()
            self.wfile.write(BODY[start:] if rng else BODY[: len(BODY) // 2])

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{s.server_port}/f"
    yield state
    s.shutdown()


def test_download_resumes_and_verifies(tmp_path, server, monkeypatch):
    import hashlib

    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    digest = hashlib.sha256(BODY).hexdigest()
    info = common.download(server["url"], tmp_path / "f", ("sha256", digest))
    assert (tmp_path / "f").read_bytes() == BODY
    assert info["sha256"] == digest
    assert server["requests"][0] is None and server["requests"][1].startswith("bytes=")
    n = len(server["requests"])
    common.download(server["url"], tmp_path / "f", ("sha256", digest))
    assert len(server["requests"]) == n  # 已存在则跳过


def test_download_rejects_bad_checksum(tmp_path, server, monkeypatch):
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    with pytest.raises(common.FetchError, match="mismatch"):
        common.download(server["url"], tmp_path / "f", ("sha256", "0" * 64))
    assert not (tmp_path / "f").exists()


def test_manifest_detects_tampering(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    assert common.verify_manifest(tmp_path) is None
    common.write_manifest(tmp_path, "1", [{"url": "u", "fetched_at": "t"}])
    assert common.verify_manifest(tmp_path)["version"] == "1"
    (tmp_path / "a.txt").chmod(0o644)
    (tmp_path / "a.txt").write_text("y")
    with pytest.raises(common.FetchError, match="sha256"):
        common.verify_manifest(tmp_path)


def test_jsonl_gz_is_byte_reproducible(tmp_path):
    for n in ("a", "b"):
        w = sources.JsonlGz(tmp_path / n)
        w.write(["β", None, ""])
        w.close()
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert json.loads(gzip.decompress((tmp_path / "a").read_bytes())) == ["β", None, ""]


def test_download_gives_up_without_progress(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(common.time, "sleep", waits.append)
    with pytest.raises(common.FetchError, match="without progress"):
        common.download("http://127.0.0.1:1/f", tmp_path / "f")
    assert waits == [15, 30, 60, 120, 240, 480, 600]


def test_aopwiki_rejects_a_file_that_is_not_the_xml_export(tmp_path, monkeypatch):
    """季度存档换成别的内容就该报错，不能把不是 AOP-Wiki 的东西当成它落盘。"""

    def fake_download(url, dest, checksum=None):
        with gzip.open(dest, "wb") as fh:
            fh.write(b"<html><body>not the export</body></html>")
        return {"bytes": dest.stat().st_size, "sha256": "x"}

    monkeypatch.setattr(sources, "download", fake_download)
    with pytest.raises(common.FetchError, match="not the AOP-Wiki XML export"):
        sources.fetch_aopwiki(tmp_path, tmp_path)
