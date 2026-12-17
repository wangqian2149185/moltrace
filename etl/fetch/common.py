"""fetch 层公共部分：下载（断点续传 + 校验）与每源 manifest。

manifest.json 是一个源"已完成"的唯一标志，最后才原子写入；
重跑时先按 manifest 复核 sha256，匹配则跳过，不匹配则报错（快照不可变）。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

CHUNK = 1 << 20
TIMEOUT = httpx.Timeout(60.0, connect=30.0)
# 连续多少次没有任何进展才放弃。间隔 15s 起翻倍、上限 10 分钟，合计约 26 分钟：
# 服务器拒绝连接可能是限流，宁可慢等也不密集重试
MAX_STALLED = 8
BACKOFF_BASE, BACKOFF_CAP = 15, 600


class FetchError(RuntimeError):
    pass


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def file_hash(path: Path, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def get_text(url: str) -> str:
    r = httpx.get(url, follow_redirects=True, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.text


# 按 DECISIONS.md 2026-12-16：脚本如实标明自己是程序，不冒充浏览器，不附个人或项目信息
USER_AGENT = "offline-snapshot-etl/1.0 (sequential low-rate batch script; python-httpx)"


def download(url: str, dest: Path, expected: tuple[str, str] | None = None) -> dict:
    """下载到 dest，返回来源信息。expected = (算法, 上游公布的十六进制校验和)。

    中断后保留 .part，下次用 Range + If-Range 续传；上游文件若已变更，服务器返回 200，从头下载。
    """
    info_path = dest.with_name(dest.name + ".info")
    if dest.exists() and info_path.exists():
        info = json.loads(info_path.read_text())
        if info["url"] == url and info["sha256"] == file_hash(dest):
            return info
    part = dest.with_name(dest.name + ".part")
    meta = dest.with_name(dest.name + ".part.meta")
    dest.parent.mkdir(parents=True, exist_ok=True)

    last_modified = None
    stalled, best = 0, 0
    while True:
        try:
            headers = {"Accept-Encoding": "identity", "User-Agent": USER_AGENT}
            validator = meta.read_text() if meta.exists() else ""
            have = part.stat().st_size if part.exists() and validator else 0
            if have:
                headers |= {"Range": f"bytes={have}-", "If-Range": validator}
            with httpx.stream(
                "GET", url, headers=headers, follow_redirects=True, timeout=TIMEOUT
            ) as r:
                if r.status_code == 416:  # 本地 .part 无法续接，丢弃重来
                    part.unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
                    raise httpx.TransportError("range not satisfiable")
                if 400 <= r.status_code < 500 and r.status_code != 429:
                    raise FetchError(f"{url}: HTTP {r.status_code}")
                r.raise_for_status()
                resumed = r.status_code == 206
                if not resumed:
                    have = 0
                last_modified = r.headers.get("last-modified")
                etag = r.headers.get("etag", "")
                meta.write_text(etag if etag and not etag.startswith("W/") else last_modified or "")
                length = r.headers.get("content-length")
                total = have + int(length) if length else None
                with part.open("ab" if resumed else "wb") as f:
                    for block in r.iter_raw():
                        f.write(block)
            size = part.stat().st_size
            if total is not None and size != total:
                raise httpx.TransportError(f"truncated: {size} of {total} bytes")
            break
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            size = part.stat().st_size if part.exists() else 0
            stalled = 1 if size > best else stalled + 1
            best = max(best, size)
            if stalled >= MAX_STALLED:
                raise FetchError(f"{url}: {e!r}, {stalled} attempts without progress") from e
            time.sleep(min(BACKOFF_BASE * 2 ** (stalled - 1), BACKOFF_CAP))

    if expected:
        actual = file_hash(part, expected[0])
        if actual != expected[1].lower():
            part.unlink()
            meta.unlink(missing_ok=True)
            raise FetchError(f"{url}: {expected[0]} mismatch, got {actual}, expected {expected[1]}")
    info = {
        "url": url,
        "bytes": part.stat().st_size,
        "sha256": file_hash(part),
        "last_modified": last_modified,
        "upstream_checksum": f"{expected[0]}:{expected[1].lower()}" if expected else None,
        "fetched_at": utcnow(),
    }
    part.replace(dest)
    meta.unlink(missing_ok=True)
    info_path.write_text(json.dumps(info, indent=2))
    return info


def discard(path: Path) -> None:
    """删除已提取完毕的大包；其校验和保留在 manifest 的 upstream 里。"""
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".info").unlink(missing_ok=True)


def write_manifest(
    src_dir: Path, version: str, upstream: list[dict], extra: dict | None = None
) -> dict:
    """登记目录中全部落盘文件。upstream 是实际下载过的官方文件（含已删除的原始包）。"""
    for p in src_dir.rglob("*.info"):
        p.unlink()
    files = {}
    for p in sorted(src_dir.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            files[str(p.relative_to(src_dir))] = {"bytes": p.stat().st_size, "sha256": file_hash(p)}
            p.chmod(0o444)
    manifest = {"version": version, "upstream": upstream, "files": files, **(extra or {})}
    tmp = src_dir / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, src_dir / "manifest.json")
    return manifest


def verify_manifest(src_dir: Path) -> dict | None:
    """无 manifest 返回 None（未完成）；有则逐文件复核，任何不符都报错。"""
    path = src_dir / "manifest.json"
    if not path.exists():
        return None
    manifest = json.loads(path.read_text())
    for name, meta in manifest["files"].items():
        f = src_dir / name
        if not f.exists():
            raise FetchError(f"{f}: listed in manifest but missing")
        if file_hash(f) != meta["sha256"]:
            raise FetchError(f"{f}: sha256 does not match manifest")
    return manifest


def source_version(manifest: dict) -> dict:
    """写入 snapshot.source_versions 的精简形式；sha256 覆盖 manifest 的全部内容。"""
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
    return {
        "version": manifest["version"],
        "fetched_at": max(u["fetched_at"] for u in manifest["upstream"]),
        "sha256": hashlib.sha256(canonical).hexdigest(),
        "files": {n: m["sha256"] for n, m in manifest["files"].items()},
    }
