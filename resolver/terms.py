"""名称归一化与 CAS 校验。ETL 与查询共用同一份实现，否则检索键会对不上。"""

from __future__ import annotations

import re
import unicodedata

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "κ": "kappa", "λ": "lambda", "ω": "omega",
}  # fmt: skip
_GREEK_TABLE = str.maketrans(_GREEK)
_ROTATION = re.compile(r"\(\s*(\+\s*/\s*-|\+-|±|\+|-)\s*\)")
_BETWEEN_DIGITS = re.compile(r"(?<=\d)[^\w⊕⊖±]+(?=\d)")
_PUNCT = re.compile(r"[^\w⊕⊖±]+")
_CAS = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")


def fold(term: str) -> str:
    """只抹平书写差异：全半角、大小写、连字符字形、首尾空白。"""
    return " ".join(unicodedata.normalize("NFKC", term).translate(_DASHES).casefold().split())


def normalize(term: str) -> str:
    """检索键：去空格与标点。两处例外，避免把不同物质压成同一个键：
    旋光标记 (+)/(-)/(±) 保留；数字之间的分隔符保留为 _（1,2- 与 12- 不同）。
    """
    s = fold(term).translate(_GREEK_TABLE)
    s = _ROTATION.sub(lambda m: {"+": "⊕", "-": "⊖"}.get(m[1], "±"), s)
    s = _BETWEEN_DIGITS.sub("_", s)
    return _PUNCT.sub("", s)


def loose(term: str) -> str:
    """忽略空格与连字符后的写法；两个写法在此相等，视为同一名称。"""
    return re.sub(r"[\s-]+", "", fold(term).translate(_GREEK_TABLE))


def looks_like_cas(term: str) -> bool:
    return _CAS.match(fold(term)) is not None


def is_valid_cas(term: str) -> bool:
    """校验位正确的 CAS 号。"""
    m = _CAS.match(fold(term))
    if not m:
        return False
    digits = (m[1] + m[2])[::-1]
    return sum(i * int(d) for i, d in enumerate(digits, 1)) % 10 == int(m[3])
