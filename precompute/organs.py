"""从 EBI anatomogram 生成 web/assets/organs.json（L1 器官图与 L2 水印共用）。

用法：python -m precompute.organs data/raw/<snapshot_id>
祖先与自身的 transform 全部展平进坐标，使用方不需要再处理 transform。
"""

import json
import math
import re
import sys
import tarfile
from pathlib import Path

from lxml import etree

OUT = Path(__file__).parents[1] / "web" / "assets" / "organs.json"
SVG = "package/lib/svg/homo_sapiens.male.svg"
OUTLINE = "human_male_outline"
LABELS = {
    "UBERON_0002107": "肝脏",
    "UBERON_0002113": "肾",
    "UBERON_0000955": "脑",
    "UBERON_0002108": "小肠",
    "UBERON_0000945": "胃",
    "UBERON_0001155": "结肠",
    "UBERON_0002048": "肺",
    "UBERON_0000948": "心脏",
    "UBERON_0001264": "胰腺",
    "UBERON_0002106": "脾",
    "UBERON_0001255": "膀胱",
    OUTLINE: "体表轮廓",
}
NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
ARGS = {"M": 2, "L": 2, "C": 6, "Z": 0}  # 素材实际用到的命令，均为绝对坐标
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def multiply(m, n):
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (
        a * p + c * q,
        b * p + d * q,
        a * r + c * s,
        b * r + d * s,
        a * t + c * u + e,
        b * t + d * u + f,
    )


def parse_transform(text):
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in re.findall(NUM, args)]
        if name == "matrix":
            n = tuple(v)
        elif name == "translate":
            n = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            n = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        else:
            raise ValueError(f"unsupported transform: {name}")
        m = multiply(m, n)
    return m


def parse_path(d):
    """[(命令, 参数)]。遇到其他命令即报错，以免静默画错。"""
    out = []
    for letter, body in re.findall(r"([A-DF-Za-df-z])([^A-DF-Za-df-z]*)", d):
        cmd = "Z" if letter == "z" else letter
        if cmd not in ARGS:
            raise ValueError(f"unsupported path command: {letter}")
        v, n = [float(x) for x in re.findall(NUM, body)], ARGS[cmd]
        if n == 0:
            out.append(("Z", []))
            continue
        if not v or len(v) % n:
            raise ValueError("incomplete path segment")
        for i in range(0, len(v), n):
            # M 之后追加的坐标对按 L 处理
            out.append(("L" if cmd == "M" and i else cmd, v[i : i + n]))
    return out


def flatten(d, m):
    a, b, c, e, tx, ty = m
    out = []
    for cmd, p in parse_path(d):
        pts = zip(p[::2], p[1::2], strict=True)
        out.append((cmd, [v for x, y in pts for v in (a * x + c * y + tx, b * x + e * y + ty)]))
    return out


def extrema(p0, p1, p2, p3):
    """三次贝塞尔在单个轴上的极值。"""
    a, b, c = 3 * (p3 - 3 * p2 + 3 * p1 - p0), 6 * (p2 - 2 * p1 + p0), 3 * (p1 - p0)
    disc = b * b - 4 * a * c
    if abs(a) < 1e-12:
        ts = [-c / b] if abs(b) > 1e-12 else []
    else:
        ts = [(-b + s * math.sqrt(disc)) / (2 * a) for s in (1, -1)] if disc >= 0 else []
    return [
        (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t * t * p2 + t**3 * p3
        for t in ts
        if 0 < t < 1
    ]


def bbox(paths):
    """曲线的真实范围。控制点可能落在曲线之外，不能直接取极值。"""
    xs, ys = [], []
    for segments in paths:
        for i, (cmd, p) in enumerate(segments):
            if cmd == "Z":
                continue
            if cmd == "C":
                x0, y0 = segments[i - 1][1][-2:]
                xs += extrema(x0, p[0], p[2], p[4])
                ys += extrema(y0, p[1], p[3], p[5])
            xs.append(p[-2])
            ys.append(p[-1])
    x, y = min(xs), min(ys)
    values = {"x": x, "y": y, "w": max(xs) - x, "h": max(ys) - y}
    return {k: round(v, 3) for k, v in values.items()}


def build(svg: bytes) -> dict:
    root = etree.fromstring(svg, etree.XMLParser(resolve_entities=False, no_network=True))
    by_id = {e.get("id"): e for e in root.iter(etree.Element) if e.get("id")}
    out = {}
    for key, label in LABELS.items():
        paths = []
        for el in by_id[key].iter("{http://www.w3.org/2000/svg}path"):
            m = IDENTITY
            for node in (*reversed(list(el.iterancestors())), el):
                m = multiply(m, parse_transform(node.get("transform")))
            paths.append(flatten(el.get("d"), m))
        if not paths:
            raise ValueError(f"{key} has no path")
        out[key] = {
            "label": label,
            "p": [
                {"d": " ".join(c + ",".join(f"{v:.3f}" for v in p) for c, p in segments)}
                for segments in paths
            ],
            "bbox": bbox(paths),
        }
    return out


def write_organs(raw: Path, out: Path = OUT) -> int:
    archive = next((raw / "anatomogram").glob("anatomogram-*.tgz"))
    with tarfile.open(archive) as t:
        organs = build(t.extractfile(SVG).read())
    text = json.dumps(organs, ensure_ascii=False, separators=(",", ":")) + "\n"
    out.write_text(text, encoding="utf-8")
    return len(organs)


if __name__ == "__main__":
    print("organs:", write_organs(Path(sys.argv[1])))
