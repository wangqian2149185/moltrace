"""生成 uniprot_subcell.tsv：UniProt 亚细胞定位词表（SL-xxxx）到 GO-CC 的官方对照。

用法：python etl/reference/make_uniprot_subcell.py subcell.txt
原文件：https://ftp.uniprot.org/pub/databases/uniprot/current_release/knowledgebase/complete/docs/subcell.txt
升级 UniProt 版本时须重新生成；版本不符时 ETL 会报错。
"""

import hashlib
import re
import sys
from pathlib import Path


def main(src: Path) -> None:
    raw = src.read_bytes()
    text = raw.decode("utf-8")
    release = re.search(r"^Release:\s+(\S+)", text, re.M)[1]
    rows = []
    for block in text.split("\n//"):
        ac = re.search(r"^AC   (SL-\d+)$", block, re.M)
        name = re.search(r"^ID   (.+)\.$", block, re.M)  # IT/IO 为拓扑与朝向，不是定位
        if ac and name:
            rows.append((ac[1], name[1], "|".join(re.findall(r"^GO   (GO:\d{7});", block, re.M))))
    out = Path(__file__).with_name("uniprot_subcell.tsv")
    head = f"# UniProt subcell.txt, CC BY 4.0\trelease={release}\tsha256="
    lines = [head + hashlib.sha256(raw).hexdigest(), *("\t".join(r) for r in sorted(rows))]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{release}: {len(rows)} locations, {sum(not r[2] for r in rows)} without GO")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
