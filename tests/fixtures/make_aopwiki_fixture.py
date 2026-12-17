"""从完整的 AOP-Wiki 导出里截取测试样本（真实记录，内容原样）。

用法：python tests/fixtures/make_aopwiki_fixture.py data/raw/<snapshot_id>

取三条 AOP：一条人类且对乙酰氨基酚是应激源的、一条保留所有权利的、一条只在非人物种上的。
连带它们引用到的事件、关系、应激源、化学物、物种与本体条目，其余一概不取。
"""

import gzip
import re
import sys
from pathlib import Path

from lxml import etree

NS = "{http://www.aopkb.org/aop-xml}"
WANTED = ("260",)  # 对乙酰氨基酚那条；另外两条按许可与物种挑
OUT = Path(__file__).parent / "resolver" / "aopwiki" / "aop-wiki.xml.gz"


def text(el, tag):
    return (el.findtext(NS + tag) or "").strip()


def main(raw: Path) -> None:
    with gzip.open(raw / "aopwiki" / "aop-wiki.xml.gz", "rb") as fh:
        root = etree.parse(fh).getroot()
    vendor = root.find(NS + "vendor-specific")
    public = {e.get("id"): e.get("aop-wiki-id") for e in vendor}

    aops = [a for a in root.iter(NS + "aop") if a.get("id")]
    chosen = [a for a in aops if public.get(a.get("id")) in WANTED]
    for a in aops:
        licence = text(a.find(NS + "status"), "wiki-license")
        if licence == "All rights reserved" and not any(
            text(x.find(NS + "status"), "wiki-license") == "All rights reserved" for x in chosen
        ):
            chosen.append(a)
    # 一条非人物种的：物种术语里没有 9606 的
    human = {e.get("id") for e in root.iter(NS + "taxonomy") if text(e, "source-id") == "9606"}
    for a in aops:
        terms = {t.get("taxonomy-id") for t in a.iter(NS + "taxonomy")}
        if terms and not (terms & human) and len(chosen) < 3:
            chosen.append(a)
            break

    keep = {a.get("id") for a in chosen}
    events, relations, stressors = set(), set(), set()
    for a in chosen:
        for el in a.iter(NS + "key-event"):
            events.add(el.get("key-event-id"))
        for tag in ("molecular-initiating-event", "adverse-outcome"):
            if (el := a.find(NS + tag)) is not None:
                events.add(el.get("key-event-id"))
        for el in a.iter(NS + "relationship"):
            relations.add(el.get("id"))
        for el in a.iter(NS + "aop-stressor"):
            stressors.add(el.get("stressor-id"))
    kers = {e.get("id"): e for e in root.iter(NS + "key-event-relationship") if e.get("id")}
    for rid in list(relations):
        if (k := kers.get(rid)) is not None:
            title = k.find(NS + "title")
            events |= {text(title, "upstream-id"), text(title, "downstream-id")}
    events.discard("")

    chemicals, taxonomy, objects = set(), set(), set()
    for el in root.iter(NS + "stressor"):
        if el.get("id") in stressors:
            chemicals |= {c.get("chemical-id") for c in el.iter(NS + "chemical-initiator")}
    for el in root.iter(NS + "key-event"):
        if el.get("id") in events:
            taxonomy |= {t.get("taxonomy-id") for t in el.iter(NS + "taxonomy")}
            objects |= {b.get("object-id") for b in el.iter(NS + "biological-event")}
    for a in chosen:
        taxonomy |= {t.get("taxonomy-id") for t in a.iter(NS + "taxonomy")}

    members = {
        "aop": keep,
        "key-event": events,
        "key-event-relationship": relations,
        "stressor": stressors,
        "chemical": chemicals,
        "taxonomy": taxonomy,
        "biological-object": objects,
    }
    # 必须在搬运元素之前做：out.append 会把元素从 root 下摘走
    add_ontology_terms(raw, root, events)

    out = etree.Element(NS + "data", nsmap={None: "http://www.aopkb.org/aop-xml"})
    for name, ids in members.items():
        for el in root.iter(NS + name):
            if el.get("id") in ids:
                out.append(el)
    refs = etree.SubElement(out, NS + "vendor-specific", vendor.attrib)
    for el in vendor:
        if el.get("id") in set().union(*members.values()):
            refs.append(el)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    body = etree.tostring(out, pretty_print=True, xml_declaration=True, encoding="UTF-8")
    with OUT.open("wb") as dest, gzip.GzipFile(fileobj=dest, mode="wb", mtime=0) as fh:
        fh.write(body)
    print(f"{OUT}: {OUT.stat().st_size} bytes, AOP {[public[a] for a in keep]}")


def add_ontology_terms(raw: Path, root, events: set[str]) -> None:
    """把样本用到的 UBERON/CL 条目及其上位补进共用的 uberon.obo（真实条目，原样追加）。

    organs.py 从那一份本体上溯器官，缺了祖先就查不到展示器官。
    """
    wanted = set()
    for el in root.iter(NS + "key-event"):
        if el.get("id") not in events:
            continue
        for tag in ("organ-term", "cell-term"):
            if (term := el.find(NS + tag)) is not None and text(term, "source-id"):
                wanted.add(text(term, "source-id"))
    if not wanted:
        return
    blocks = {}
    for block in (raw / "uberon" / "uberon.obo").read_text(encoding="utf-8").split("\n\n[Term]\n"):
        if found := re.search(r"^id: (\S+)", block, re.M):
            blocks[found.group(1)] = block
    chain, queue = set(), list(wanted)
    while queue:
        term = queue.pop()
        if term in chain or term not in blocks:
            continue
        chain.add(term)
        queue += re.findall(r"^is_a: (\S+)", blocks[term], re.M)
        queue += re.findall(r"^relationship: part_of (\S+)", blocks[term], re.M)
    obo = OUT.parents[1] / "uberon" / "uberon.obo"
    have = set(re.findall(r"^id: (\S+)", obo.read_text(encoding="utf-8"), re.M))
    missing = sorted(chain - have)
    if missing:
        with obo.open("a", encoding="utf-8") as fh:
            for term in missing:
                fh.write("\n\n[Term]\n" + blocks[term].split("\n\n", 1)[0].lstrip("\n"))
    print(f"uberon.obo: 追加 {len(missing)} 个条目")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
