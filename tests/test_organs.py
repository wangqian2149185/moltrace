"""T5：器官图资源的生成与一致性。"""

import json
import os
from pathlib import Path

import pytest

from precompute.organs import LABELS, OUT, OUTLINE, bbox, build, parse_path, write_organs

ROOT = Path(__file__).parents[1]
FULL = os.environ.get("MOLTRACE_SNAPSHOT")


def svg(body: str) -> bytes:
    others = "".join(f'<path id="{k}" d="M 0,0 L 1,1 Z"/>' for k in LABELS if k != "UBERON_0002113")
    return f'<svg xmlns="http://www.w3.org/2000/svg">{others}{body}</svg>'.encode()


def test_ancestor_and_own_transforms_are_flattened():
    kidney = (
        '<g transform="translate(10,20)"><g id="UBERON_0002113" transform="matrix(2,0,0,3,1,1)">'
        '<path transform="scale(2)" d="M 1,1 2,1 L 2,2 Z"/></g></g>'
    )
    got = build(svg(kidney))["UBERON_0002113"]
    assert got["bbox"] == {"x": 15.0, "y": 27.0, "w": 4.0, "h": 6.0}
    assert list(got["p"][0]) == ["d"]
    assert got["p"][0]["d"] == "M15.000,27.000 L19.000,27.000 L19.000,33.000 Z"


def test_bbox_uses_the_curve_not_its_control_points():
    assert bbox([parse_path("M 0,0 C 0,4 4,4 4,0")]) == {"x": 0, "y": 0, "w": 4, "h": 3}


@pytest.mark.parametrize("d", ["m 1,1 2,2", "M 1,1 A 1,1 0 0 1 2,2", "M 1,1 L 2"])
def test_unsupported_or_broken_paths_are_errors(d):
    with pytest.raises(ValueError):
        parse_path(d)


def test_committed_resource_has_every_organ_inside_the_body():
    organs = json.loads(OUT.read_text())
    assert set(organs) == set(LABELS)
    body = organs[OUTLINE]["bbox"]
    for key, o in organs.items():
        b = o["bbox"]
        assert b["w"] > 0 and b["h"] > 0, key
        assert b["x"] >= body["x"] and b["x"] + b["w"] <= body["x"] + body["w"], key
        assert b["y"] >= body["y"] and b["y"] + b["h"] <= body["y"] + body["h"], key


def test_page_reads_the_shared_resource():
    page = (ROOT / "web" / "index.html").read_text()
    assert "fetch('assets/organs.json')" in page
    assert "ORGANS = {" not in page


def test_committed_resource_matches_a_rebuild(tmp_path):
    if not FULL:
        pytest.skip("MOLTRACE_SNAPSHOT not set")
    out = tmp_path / "organs.json"
    write_organs(ROOT / "data" / "raw" / FULL.split("|")[1], out)
    assert out.read_bytes() == OUT.read_bytes()
