"""从 mysqldump 文本中按表提取行。严格解析：遇到任何不认识的结构直接报错，不跳过。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

_CREATE = re.compile(rb"CREATE TABLE `(\w+)` \(")
_COLUMN = re.compile(rb"\s+`(\w+)` ")
_INSERT = re.compile(rb"INSERT INTO `(\w+)` VALUES ")
# 一个值 + 其后的分隔符。占有量词避免超长字符串上的回溯
_VALUE = re.compile(rb"(?:'((?:[^'\\]++|\\.|'')*+)'|([^,()'\s]++))([,)])", re.DOTALL)
_ESCAPE = re.compile(rb"\\(.)|''", re.DOTALL)
_ESCAPES = {b"0": b"\0", b"b": b"\b", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"Z": b"\x1a"}


class DumpError(ValueError):
    pass


def _unescape(raw: bytes) -> str:
    if b"\\" in raw or b"''" in raw:
        raw = _ESCAPE.sub(lambda m: b"'" if m[1] is None else _ESCAPES.get(m[1], m[1]), raw)
    return raw.decode("utf-8")


def parse_insert(line: bytes, pos: int, ncols: int) -> Iterator[list[str | None]]:
    """逐行产出。数字保留原始文本；SQL NULL → None，与空字符串区分。"""
    while True:
        if line[pos : pos + 1] != b"(":
            raise DumpError(f"expected '(' at {pos}: {line[pos : pos + 60]!r}")
        pos += 1
        row: list[str | None] = []
        while True:
            m = _VALUE.match(line, pos)
            if not m:
                raise DumpError(f"unparsable value at {pos}: {line[pos : pos + 60]!r}")
            if m[1] is not None:
                row.append(_unescape(m[1]))
            else:
                row.append(None if m[2] == b"NULL" else m[2].decode("ascii"))
            pos = m.end()
            if m[3] == b")":
                break
        if len(row) != ncols:
            raise DumpError(f"row has {len(row)} values, table has {ncols} columns")
        yield row
        sep = line[pos : pos + 1]
        if sep == b";":
            return
        if sep != b",":
            raise DumpError(f"expected ',' or ';' at {pos}: {line[pos : pos + 60]!r}")
        pos += 1


def iter_tables(
    lines: Iterable[bytes], wanted: set[str]
) -> Iterator[tuple[str, list[str], Iterator[list]]]:
    """产出 (表名, 列名, 行迭代器片段)。同一张表会出现多次，首次片段为空行迭代器（仅宣告列）。"""
    columns: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        if current is not None:
            if m := _COLUMN.match(line):
                columns[current].append(m[1].decode())
            elif line.startswith(b")"):
                yield current, columns[current], iter(())
                current = None
            continue
        if m := _INSERT.match(line):
            name = m[1].decode()
            if name in wanted:
                if name not in columns:
                    raise DumpError(f"INSERT into {name} before CREATE TABLE")
                yield name, columns[name], parse_insert(line, m.end(), len(columns[name]))
        elif m := _CREATE.match(line):
            name = m[1].decode()
            if name in wanted:
                columns[name] = []
                current = name
        elif line.startswith(b"INSERT"):
            raise DumpError(f"unrecognised INSERT: {line[:80]!r}")
