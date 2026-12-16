"""分子解析：任意字符串 → 唯一 compound，或候选列表，或分类明确的失败。

三种结果，没有第四种（CLAUDE.md R2）：
  resolved   唯一命中。needs_confirmation=True 时 UI 必须先让用户确认
  ambiguous  多个候选，由用户选择，绝不自动取第一个
  failed     failure 给出原因
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel
from rdkit import Chem, RDLogger

from resolver.terms import fold, is_valid_cas, looks_like_cas, loose, normalize

RDLogger.DisableLog("rdApp.*")

MAX_INPUT = 4000
MAX_CANDIDATES = 50

InputType = Literal["inchikey", "inchi", "chembl_id", "pubchem_cid", "cas", "smiles", "name"]
Failure = Literal["unrecognized_format", "not_in_snapshot", "no_structure_identifier"]

MESSAGES = {
    "unrecognized_format": "无法识别输入的格式",
    "not_in_snapshot": "格式正确，但该分子不在本快照收录范围内",
    "no_structure_identifier": "来源库有此条目，但没有结构标识符（InChIKey），无法关联通路",
}

_INCHIKEY = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")
_INCHIKEY_LIKE = re.compile(r"^[A-Z]{14}-[A-Z0-9-]*$")
_CHEMBL = re.compile(r"^CHEMBL\d+$", re.I)
_CID = re.compile(r"^(?:(?:pubchem\s*)?cid\s*:?\s*)?(\d+)$", re.I)
_CAS_PREFIX = re.compile(r"^cas(?:\s*(?:号|登记号|no\.?|rn|number))?\s*[:#]?\s*(?=\d)", re.I)
CAS_HINT = "可以改用 CAS 号查询，例如 103-90-2；CAS 号比名称更确切"
MIXTURE_HINT = "如果要查的是混合物，请改为输入其中具体组分的名称或 CAS 号"
UNNAMED_NOTE = "来源库没有给出该记录的名称，无法核实它是纯净物还是混合物，请确认后再继续"
# 名称里不会出现、只有结构式才用的写法
_SMILES_ONLY = re.compile(
    r"[=#@\\]|\[[A-Za-z0-9+\-@]+\]|[A-Za-z]\(|\)[A-Za-z]|[cnosCNOS]\d[A-Za-z(]"
)


_METALS = frozenset(
    [3, 4, 11, 12, 13, *range(19, 32), *range(37, 51), *range(55, 84), *range(87, 113)]
)


def structure_key(mol) -> str:
    """标准 InChIKey；无法生成时为空串。"""
    if mol is None or not mol.GetNumAtoms():
        return ""
    if key := Chem.MolToInchiKey(mol):
        return key
    # InChI 不接受配位键（N->Pt）。断开配位键正是标准 InChI 对金属配合物的规定处理
    dative = [b for b in mol.GetBonds() if b.GetBondType() == Chem.BondType.DATIVE]
    if not dative:
        return ""
    cut = Chem.RWMol(mol)
    for b in dative:
        cut.RemoveBond(b.GetBeginAtomIdx(), b.GetEndAtomIdx())
    return Chem.MolToInchiKey(cut.GetMol())


def mixture_keys(smiles: str | None) -> list[str]:
    """记录含多个不同的中性分子时，返回各组分的 InChIKey，按结构式中的顺序。

    含离子或金属的记录是盐或配合物，不是复方；任一片段无法生成键时不给出残缺清单。
    """
    if not smiles or "." not in smiles:
        return []
    mol = Chem.MolFromSmiles(smiles)
    if mol is None or any(a.GetAtomicNum() in _METALS for a in mol.GetAtoms()):
        return []
    parts = Chem.GetMolFrags(mol, asMols=True)
    if any(Chem.GetFormalCharge(p) for p in parts):
        return []
    keys = list(dict.fromkeys(structure_key(p) for p in parts))
    return keys if len(keys) > 1 and "" not in keys else []


class Compound(BaseModel):
    inchikey: str
    inchikey_source: str
    name_en: str | None
    source_db: str
    source_record_id: str
    pubchem_cids: list[str]
    parent_inchikey: str | None


class Component(BaseModel):
    inchikey: str
    compound: Compound | None  # None = 本快照未收录该组分


class Candidate(BaseModel):
    compound: Compound
    basis: list[str]  # 命中依据，如 "pubchem 名称: Paracetamol"


class Resolution(BaseModel):
    query: str
    status: Literal["resolved", "ambiguous", "failed"]
    input_type: InputType | None = None
    compound: Compound | None = None
    # 靶点与通路一律挂在它上面。来源库没有母体记录时就是 compound 自身
    data_inchikey: str | None = None
    basis: list[str] = []
    # 来源库把多个不同结构写在同一条记录里（如复方）。只列出，不判断主次，也不合并数据
    components: list[Component] = []
    candidates: list[Candidate] = []
    candidates_truncated: bool = False
    needs_confirmation: bool = False
    notes: list[str] = []
    failure: Failure | None = None
    message: str | None = None
    hint: str | None = None  # 下一步建议，UI 须与 message 一并显示


_COLUMNS = (
    "c.id, c.inchikey, c.inchikey_source, c.name_en, c.source_db, c.source_record_id,"
    " c.pubchem_cids, c.parent_inchikey"
)


def _compound(row) -> Compound:
    return Compound(
        inchikey=row[1],
        inchikey_source=row[2],
        name_en=row[3],
        source_db=row[4],
        source_record_id=row[5],
        pubchem_cids=row[6],
        parent_inchikey=row[7],
    )


class Resolver:
    def __init__(self, conn, snapshot_id: str):
        self.conn = conn
        self.snapshot_id = snapshot_id

    def resolve(self, query: str) -> Resolution:
        text = query.strip()
        if not text or len(text) > MAX_INPUT or "\x00" in text:
            return self._fail(query, None, "unrecognized_format")
        key = text.removeprefix("InChIKey=").upper()
        if _INCHIKEY.match(key):
            return self._by_structure(query, "inchikey", key)
        if _INCHIKEY_LIKE.match(key):
            return self._fail(query, None, "unrecognized_format")
        if text.startswith("InChI="):
            mol = Chem.MolFromInchi(text)
            return self._by_mol(query, "inchi", mol)
        if _CHEMBL.match(text):
            return self._by_chembl(query, text.upper())
        if m := _CID.match(text):
            rows = self._select("c.pubchem_cids @> ARRAY[%s]", str(int(m[1])))
            return self._decide(query, "pubchem_cid", rows, [f"pubchem CID {int(m[1])}"])
        # fold 把全角冒号、全角数字和各种连字符统一后再去前缀
        cas = _CAS_PREFIX.sub("", fold(text))
        if looks_like_cas(cas):
            if not is_valid_cas(cas):
                return self._fail(query, "cas", "unrecognized_format", "CAS 号校验位不正确")
            return self._by_cas(query, cas)
        return self._by_name_or_smiles(query, text)

    # ---- 各输入类型 ----

    def _by_chembl(self, query: str, chembl_id: str) -> Resolution:
        rows = self._select("c.source_db = 'chembl' AND c.source_record_id = %s", chembl_id)
        if (
            not rows
            and self.conn.execute(
                "SELECT 1 FROM unkeyed_molecule WHERE snapshot_id = %s AND source_db = 'chembl'"
                " AND source_record_id = %s",
                (self.snapshot_id, chembl_id),
            ).fetchone()
        ):
            return self._fail(query, "chembl_id", "no_structure_identifier", unkeyed={chembl_id})
        return self._decide(query, "chembl_id", rows, [f"chembl {chembl_id}"])

    def _by_mol(self, query: str, kind: InputType, mol) -> Resolution:
        key = structure_key(mol)
        if not key:
            detail = "结构可以读取，但无法生成 InChIKey" if mol is not None else None
            return self._fail(query, kind, "unrecognized_format", detail)
        return self._by_structure(query, kind, key)

    def _by_structure(self, query: str, kind: InputType, key: str) -> Resolution:
        rows = self._select("c.inchikey = %s", key)
        if rows:
            res = self._decide(query, kind, rows, [f"InChIKey {key}"])
            if rows[0][2] != "chembl":
                # 标准 InChI 不编码金属配位几何：顺铂与反铂的键相同，结构输入无法区分
                res.needs_confirmation = True
                res.notes.append("InChIKey 不区分配位异构体（如顺式与反式），请确认是否为此分子")
            return res
        rows = self._select("left(c.inchikey, 14) = %s", key[:14])
        if not rows:
            return self._fail(query, kind, "not_in_snapshot")
        basis = "仅连接骨架相同，立体构型、同位素或质子化状态不同"
        return self._candidates(query, kind, {r[0]: (r, [basis]) for r in rows})

    def _by_cas(self, query: str, cas: str) -> Resolution:
        hits, unkeyed = self._terms(cas, cas_only=True)
        if not hits:
            reason = "no_structure_identifier" if unkeyed else "not_in_snapshot"
            return self._fail(query, "cas", reason, unkeyed=unkeyed)
        if len(hits) > 1:
            return self._candidates(query, "cas", hits)
        (row, basis) = next(iter(hits.values()))
        res = self._resolved(query, "cas", row, basis)
        # 聚合来源的 CAS 非权威：至少两个独立来源一致才算确认
        if len({b.split(" ", 1)[0] for b in basis}) < 2:
            res.needs_confirmation = True
            res.notes.append("该 CAS 号只有一个来源支持，请确认是否为此分子")
        return res

    def _by_name_or_smiles(self, query: str, text: str) -> Resolution:
        hits, unkeyed = self._terms(text)
        # 策展来源说此名称没有单一结构（混合物、生物药），而有结构的命中全来自聚合来源：
        # 采信策展来源。否则"庆大霉素"会落到它的某一个组分上
        if unkeyed and not any(b.startswith("chembl ") for _, bs in hits.values() for b in bs):
            hits = {}
        mol = None
        if not re.search(r"\s", text) and text.isascii():
            mol = Chem.MolFromSmiles(text)
        if not hits:
            if mol is not None and mol.GetNumAtoms():
                res = self._by_mol(query, "smiles", mol)
                if res.status != "failed" or not unkeyed:
                    return res
            if unkeyed:
                return self._fail(query, "name", "no_structure_identifier", unkeyed=unkeyed)
            if _SMILES_ONLY.search(text) and mol is None and not re.search(r"\s", text):
                return self._fail(query, "smiles", "unrecognized_format", "SMILES 无法解析")
            if not re.search(r"[^\W\d_]", text):
                return self._fail(query, None, "unrecognized_format")
            return self._fail(query, "name", "not_in_snapshot")

        # 同一字符串既是名称又是合法 SMILES（如 "CCO"）且指向不同分子时，交给用户选
        if mol is not None and mol.GetNumAtoms():
            key = structure_key(mol)
            for r in self._select("c.inchikey = %s", key) if key else []:
                hits.setdefault(r[0], (r, []))[1].append(f"SMILES 对应的 InChIKey {key}")
        chosen = self._same_parent(hits)
        if chosen is None:
            return self._candidates(query, "name", hits)
        row, basis = chosen
        res = self._resolved(query, "name", row, basis)
        if len(hits) > 1:
            res.notes.append(f"该名称也用于同一母体的其他 {len(hits) - 1} 种形式，已取母体")
        if not any(loose(b.split(": ", 1)[-1]) == loose(text) for b in basis):
            res.needs_confirmation = True
            res.notes.append("仅在忽略标点后匹配，请确认是否为此分子")
        if unkeyed:
            res.needs_confirmation = True
            ids = "、".join(sorted(unkeyed)[:5])
            res.notes.append(f"另有同名但无结构标识符的条目：{ids}")
        return res

    # ---- 查询与判定 ----

    def _select(self, where: str, *params) -> list:
        return self.conn.execute(
            # 先物化再排序：否则规划器会为了 ORDER BY ... LIMIT 沿主键索引逐行过滤全表
            f"WITH c AS MATERIALIZED (SELECT * FROM compound c"
            f" WHERE c.snapshot_id = %s AND {where})"
            f" SELECT {_COLUMNS} FROM c ORDER BY c.inchikey LIMIT {MAX_CANDIDATES + 1}",
            (self.snapshot_id, *params),
        ).fetchall()

    def _terms(self, text: str, cas_only: bool = False) -> tuple[dict, set[str]]:
        """返回 ({compound.id: (行, 依据)}, 无键条目 ID)。写法一致的命中优先于去标点后的命中。"""
        norm = normalize(text)
        if not norm:
            return {}, set()
        extra = "AND s.is_cas" if cas_only else ""
        rows = self.conn.execute(
            f"SELECT {_COLUMNS}, s.source_db, s.term_raw FROM synonym s"
            f" JOIN compound c ON c.id = s.compound_id"
            f" WHERE s.term_norm = %s AND c.snapshot_id = %s {extra}"
            f" ORDER BY c.inchikey, s.source_db, s.term_raw",
            (norm, self.snapshot_id),
        ).fetchall()
        others = self.conn.execute(
            f"SELECT u.source_record_id, s.term_raw FROM synonym s"
            f" JOIN unkeyed_molecule u ON u.id = s.unkeyed_id"
            f" WHERE s.term_norm = %s AND u.snapshot_id = %s {extra}",
            (norm, self.snapshot_id),
        ).fetchall()
        want = loose(text)
        if any(loose(r[-1]) == want for r in rows) or any(loose(o[1]) == want for o in others):
            rows = [r for r in rows if loose(r[-1]) == want]
            others = [o for o in others if loose(o[1]) == want]
        hits: dict = {}
        label = "CAS" if cas_only else "名称"
        for r in rows:
            hits.setdefault(r[0], (r, []))[1].append(f"{r[-2]} {label}: {r[-1]}")
        return hits, {o[0] for o in others}

    @staticmethod
    def _same_parent(hits: dict):
        """全部命中属于同一母体、且母体本身也在命中之列 → 取母体；否则不替用户决定。"""
        if len(hits) == 1:
            return next(iter(hits.values()))
        parents = {row[7] for row, _ in hits.values()}
        if len(parents) == 1 and None not in parents:
            for row, basis in hits.values():
                if row[1] in parents:
                    return row, basis
        return None

    def _decide(self, query: str, kind: InputType, rows: list, basis: list[str]) -> Resolution:
        if not rows:
            return self._fail(query, kind, "not_in_snapshot")
        if len(rows) == 1:
            return self._resolved(query, kind, rows[0], basis)
        return self._candidates(query, kind, {r[0]: (r, basis) for r in rows})

    def _resolved(self, query: str, kind: InputType, row, basis: list[str]) -> Resolution:
        c = _compound(row)
        data_key = c.parent_inchikey or c.inchikey
        # 名称或 CAS 命中一条来源库没有命名的记录：聚合来源常把混合物的名称挂在单一结构上
        unnamed = kind in ("name", "cas") and not c.name_en
        return Resolution(
            query=query,
            status="resolved",
            input_type=kind,
            compound=c,
            data_inchikey=data_key,
            basis=list(basis),
            components=self._components(data_key),
            needs_confirmation=unnamed,
            notes=[UNNAMED_NOTE] if unnamed else [],
        )

    def _components(self, inchikey: str) -> list[Component]:
        row = self.conn.execute(
            "SELECT smiles FROM compound WHERE snapshot_id = %s AND inchikey = %s",
            (self.snapshot_id, inchikey),
        ).fetchone()
        keys = mixture_keys(row[0]) if row else []
        if not keys:
            return []
        found = {r[1]: _compound(r) for r in self._select("c.inchikey = ANY(%s)", keys)}
        return [Component(inchikey=k, compound=found.get(k)) for k in keys]

    def _candidates(self, query: str, kind: InputType, hits: dict) -> Resolution:
        # 策展名称命中的排在前面，仅影响展示顺序，不代替用户选择
        ranked = sorted(hits.values(), key=lambda h: not any(b.startswith("chembl ") for b in h[1]))
        items = [Candidate(compound=_compound(r), basis=b) for r, b in ranked]
        return Resolution(
            query=query,
            status="ambiguous",
            input_type=kind,
            candidates=items[:MAX_CANDIDATES],
            candidates_truncated=len(items) > MAX_CANDIDATES,
            message="该输入对应多个分子，请选择",
        )

    def _fail(
        self,
        query: str,
        kind: InputType | None,
        failure: Failure,
        detail: str | None = None,
        unkeyed: set[str] | None = None,
    ) -> Resolution:
        message = MESSAGES[failure]
        if failure == "not_in_snapshot" and kind in ("name", "cas"):
            # 名称或 CAS 没有记录，不等于分子没有收录
            message = f"本快照中没有此{'名称' if kind == 'name' else ' CAS 号'}的记录"
        message += f"：{detail}" if detail else ""
        hint = None
        # 只在换成 CAS 号有用时提示：已经输入 CAS，或来源库本就没有结构标识符时，提示无意义
        if failure != "no_structure_identifier":
            hint = CAS_HINT if kind in (None, "name") else None
        elif self.conn.execute(
            # 抗体、蛋白等类型明确不是混合物，提示无意义
            "SELECT 1 FROM unkeyed_molecule WHERE snapshot_id = %s AND source_record_id = ANY(%s)"
            " AND coalesce(molecule_type, 'Unknown') IN ('Small molecule', 'Unknown') LIMIT 1",
            (self.snapshot_id, list(unkeyed or ())),
        ).fetchone():
            hint = MIXTURE_HINT
        return Resolution(
            query=query,
            status="failed",
            input_type=kind,
            failure=failure,
            message=message,
            hint=hint,
        )
