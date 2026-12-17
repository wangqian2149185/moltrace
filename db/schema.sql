-- schema.sql — 规范化图的最小可用 schema
-- 原则：provenance 必填；无主键不入库；证据分级强约束

CREATE TYPE entity_type  AS ENUM ('compound','protein','gene','metabolite','complex','event','outcome','pathway');
CREATE TYPE evidence_tier AS ENUM ('A','B','C','D');
CREATE TYPE pathway_class AS ENUM ('metabolism','pharmacodynamics','toxicology','transport','other');
CREATE TYPE ref_type      AS ENUM ('pmid','doi','patent','regulatory','db_record');

-- 快照版本：每次全量 ETL 生成一条
CREATE TABLE snapshot (
  id              text PRIMARY KEY,              -- '2026-12-reactome91-chembl37'
  built_at        timestamptz NOT NULL DEFAULT now(),
  source_versions jsonb NOT NULL,                -- {"chembl":"37","reactome":"91",...}
  notes           text
);

-- 实体
CREATE TABLE entity (
  id            bigserial PRIMARY KEY,
  snapshot_id   text NOT NULL REFERENCES snapshot(id),
  type          entity_type NOT NULL,
  primary_id    text NOT NULL,                   -- InChIKey / UniProt acc / UBERON / ...
  name_en       text NOT NULL,
  name_zh       text,
  xrefs         jsonb NOT NULL DEFAULT '{}',     -- {"pubchem_cid":"1983","chembl":"CHEMBL112"}
  organ_uberon  text,                            -- UBERON:0002107
  cc_go         text[],                          -- GO:0005829 亚细胞区室，可多值
  pdb_ids       text[],                          -- 空数组 = 明确无结构数据，不是未知
  source_db     text NOT NULL,
  source_record_id text NOT NULL,
  tier          evidence_tier NOT NULL,
  UNIQUE (snapshot_id, type, primary_id)
);

-- 边（相互作用 / 转化 / 级联步骤）
CREATE TABLE edge (
  id             bigserial PRIMARY KEY,
  snapshot_id    text NOT NULL REFERENCES snapshot(id),
  source_entity  bigint NOT NULL REFERENCES entity(id),
  target_entity  bigint NOT NULL REFERENCES entity(id),
  interaction    text NOT NULL,                  -- ChEMBL action_type 或 Reactome 反应类型
  class          pathway_class NOT NULL,
  organ_uberon   text,
  cc_go          text,
  tier           evidence_tier NOT NULL,
  -- B 级遍历专用：必须可回溯
  derived_from   bigint REFERENCES edge(id),
  hop_count      smallint,
  traversal_path jsonb,                          -- 每一步的反应 ID
  conflict_flag  boolean NOT NULL DEFAULT false, -- 多源结论不一致
  UNIQUE (snapshot_id, source_entity, target_entity, interaction)
);

-- 来源：一条边可来自多个库，累加不覆盖
CREATE TABLE edge_source (
  edge_id          bigint NOT NULL REFERENCES edge(id) ON DELETE CASCADE,
  source_db        text NOT NULL,
  source_record_id text NOT NULL,
  share_alike      boolean NOT NULL DEFAULT false,  -- PharmGKB / ChEMBL = true
  PRIMARY KEY (edge_id, source_db, source_record_id)
);

-- 证据：A/B/C 级至少一条（见下方约束触发器）
CREATE TABLE evidence (
  id         bigserial PRIMARY KEY,
  edge_id    bigint REFERENCES edge(id) ON DELETE CASCADE,
  entity_id  bigint REFERENCES entity(id) ON DELETE CASCADE,
  kind       ref_type NOT NULL,
  ref_id     text NOT NULL,                     -- PMID / DOI / 专利号
  citation   text,
  from_db    text NOT NULL,                     -- 该引用是哪个库带来的
  CHECK (edge_id IS NOT NULL OR entity_id IS NOT NULL)
);

CREATE INDEX ON entity (snapshot_id, primary_id);
CREATE INDEX ON entity (snapshot_id, organ_uberon);
CREATE INDEX ON edge (snapshot_id, source_entity);
CREATE INDEX ON edge (snapshot_id, target_entity);
CREATE INDEX ON evidence (edge_id);

-- 规则 R3 的数据库级兜底：A/B/C 级的边必须有证据
CREATE OR REPLACE FUNCTION check_edge_evidence() RETURNS trigger AS $$
BEGIN
  IF NEW.tier IN ('A','B','C') AND NOT EXISTS (
    SELECT 1 FROM evidence WHERE edge_id = NEW.id
  ) THEN
    RAISE EXCEPTION 'edge % is tier % but has no evidence (violates R3)', NEW.id, NEW.tier;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
-- 以 CONSTRAINT TRIGGER DEFERRABLE 方式挂载，允许同事务内先插边再插证据
CREATE CONSTRAINT TRIGGER edge_evidence_check
  AFTER INSERT OR UPDATE ON edge
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION check_edge_evidence();

-- 覆盖率视图：用于首页披露与回归测试
CREATE VIEW coverage AS
SELECT e.snapshot_id, e.primary_id, e.name_en,
       count(*) FILTER (WHERE ed.tier='A') AS tier_a_edges,
       count(*) FILTER (WHERE ed.tier='B') AS tier_b_edges,
       count(*) FILTER (WHERE ed.tier='C') AS tier_c_edges
FROM entity e
LEFT JOIN edge ed ON ed.source_entity = e.id
WHERE e.type = 'compound'
GROUP BY e.snapshot_id, e.primary_id, e.name_en;

-- 迁移：在上面的基线之上按序应用，新库与已有库走同一份 SQL
\ir migrations/0001_provenance_guards.sql
\ir migrations/0002_resolver.sql
\ir migrations/0003_mechanism.sql
\ir migrations/0004_protein_location.sql
\ir migrations/0005_protein_organ.sql
\ir migrations/0006_reaction.sql
\ir migrations/0007_pathway_path.sql
\ir migrations/0008_tox_cascade.sql
\ir migrations/0009_tox_display_organ.sql
