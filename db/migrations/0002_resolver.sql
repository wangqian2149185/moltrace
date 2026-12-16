-- 0002 — 解析层：分子登记表与同义词
-- compound 派生自 ChEMBL（CC BY-SA 3.0），属 ShareAlike 层，须能整层剥离；synonym 按 source_db 区分来源。

BEGIN;

-- 有 InChIKey、可解析的分子
CREATE TABLE compound (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  inchikey         text NOT NULL CHECK (inchikey ~ '^[A-Z]{14}-[A-Z]{10}-[A-Z]$'),
  inchikey_source  text NOT NULL CHECK (inchikey_source IN ('chembl','wikidata')),
  parent_inchikey  text,                          -- NULL = ChEMBL 无母体记录（不是"自身即母体"）
  name_en          text,                          -- NULL = ChEMBL 无首选名
  smiles           text,
  pubchem_cids     text[] NOT NULL DEFAULT '{}',  -- UniChem 映射
  source_db        text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),
  tier             evidence_tier NOT NULL,
  UNIQUE (snapshot_id, inchikey),
  UNIQUE (snapshot_id, source_record_id)
);
CREATE INDEX compound_skeleton ON compound (snapshot_id, left(inchikey, 14));
CREATE INDEX compound_cids ON compound USING gin (pubchem_cids);

-- 库里有记录但没有 InChIKey（多为生物药、混合物）：按 CLAUDE.md §3 不入 compound，
-- 单列出来是为了如实告诉用户"有记录但缺标识符"，而不是"库中无此分子"
CREATE TABLE unkeyed_molecule (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  name_en          text,
  molecule_type    text,
  source_db        text NOT NULL,
  source_record_id text NOT NULL,
  UNIQUE (snapshot_id, source_record_id)
);

-- 一个名称指向 compound 或 unkeyed_molecule 之一；snapshot 经由所指向的行确定
CREATE TABLE synonym (
  compound_id bigint REFERENCES compound(id) ON DELETE CASCADE,
  unkeyed_id  bigint REFERENCES unkeyed_molecule(id) ON DELETE CASCADE,
  term_norm   text NOT NULL,                      -- resolver.terms.normalize()
  term_raw    text NOT NULL,
  source_db   text NOT NULL CHECK (source_db IN ('chembl','pubchem','wikidata')),
  is_cas      boolean NOT NULL,
  CHECK (num_nonnulls(compound_id, unkeyed_id) = 1)
);
-- hash：系统命名可能超过 btree 的单行上限，且只需等值查询
CREATE INDEX synonym_term ON synonym USING hash (term_norm);

COMMIT;
