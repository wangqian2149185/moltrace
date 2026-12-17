-- 0006 — 反应（M2 · P2）
--
-- edge 只能表示"分子 → 蛋白"。代谢的一步是"底物 → 产物，由某个酶催化"，
-- 拆成两两关系会丢失"谁催化哪一步"，所以单独建表。
--
-- 许可隔离（DECISIONS.md 2026-12-17）：按 source_db 分区，一个来源一张分区表。
-- 移除某一层只需 DROP TABLE <分区>，不必逐行删，也不影响其他来源。
-- PharmGKB/ClinPGx 的许可除 ShareAlike 外还规定数据不得出售，故单列 no_sale。

BEGIN;

CREATE TABLE reaction (
  id               bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  source_db        text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),
  pathway_id       text NOT NULL CHECK (btrim(pathway_id) <> ''),  -- 来源库通路 ID
  pathway_name     text,
  kind             text NOT NULL CHECK (kind IN (
    'conversion',        -- 底物转化为产物
    'transport',         -- 跨膜转运
    'activation',        -- 调控：激活
    'inhibition',        -- 调控：抑制
    'complex_assembly',  -- 形成复合物
    'leads_to'           -- 导致某结局（来源库原语义，不作因果推断）
  )),
  class            pathway_class NOT NULL,
  organ_uberon     text CHECK (organ_uberon ~ '^UBERON:[0-9]{7}$'),
  -- 器官从哪来：source = 来源库直接给出；cell_type_ontology = 由细胞类型按本体向上映射
  organ_basis      text CHECK (organ_basis IN ('source', 'cell_type_ontology')),
  cell_type_cl     text CHECK (cell_type_cl ~ '^CL:[0-9]{7}$'),
  cell_type_raw    text,                     -- 来源库原文，映射不到时也要留下
  cc_go            text[] NOT NULL DEFAULT '{}',
  tier             evidence_tier NOT NULL,
  share_alike      boolean NOT NULL DEFAULT false,
  no_sale          boolean NOT NULL DEFAULT false,
  description      text,                     -- 来源库原文
  PRIMARY KEY (id, source_db),
  UNIQUE (snapshot_id, source_db, source_record_id),
  CONSTRAINT reaction_organ_needs_basis CHECK ((organ_uberon IS NULL) = (organ_basis IS NULL))
) PARTITION BY LIST (source_db);
COMMENT ON TABLE reaction IS
  '一步反应。参与者在 reaction_participant，证据在 reaction_evidence。按来源分区以便整层剥离';

CREATE TABLE reaction_participant (
  reaction_id bigint NOT NULL,
  source_db   text NOT NULL,
  role        text NOT NULL CHECK (role IN ('substrate','product','enzyme','transporter')),
  entity_id   bigint NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
  source_name text NOT NULL CHECK (btrim(source_name) <> ''),  -- 来源库原名
  source_id   text,                                            -- 来源库标识符，如 PA449053
  PRIMARY KEY (reaction_id, source_db, role, entity_id),
  FOREIGN KEY (reaction_id, source_db) REFERENCES reaction(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

CREATE TABLE reaction_evidence (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  reaction_id bigint NOT NULL,
  source_db   text NOT NULL,
  kind        ref_type NOT NULL,
  ref_id      text NOT NULL CHECK (btrim(ref_id) <> ''),
  from_db     text NOT NULL CHECK (btrim(from_db) <> ''),
  url         text,
  PRIMARY KEY (id, source_db),
  UNIQUE (reaction_id, source_db, kind, ref_id),
  FOREIGN KEY (reaction_id, source_db) REFERENCES reaction(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

-- 来源库有这一步，但画不出来。原因必须留下（R2），不得静默丢弃
CREATE TABLE reaction_gap (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id   text NOT NULL REFERENCES snapshot(id),
  source_db     text NOT NULL CHECK (btrim(source_db) <> ''),
  pathway_id    text NOT NULL CHECK (btrim(pathway_id) <> ''),
  pathway_name  text,
  reason        text NOT NULL CHECK (reason IN (
    'participant_without_identifier',  -- 来源库只给名称，映射不到主键
    'participant_not_in_snapshot',     -- 有标识符，但本快照未收录该实体
    'enzyme_not_in_uniprot',           -- 基因映射不到 UniProt 人类 reviewed 条目
    'no_evidence',                     -- 这一步没有任何可验证证据（R3）
    'pathway_in_progress',             -- 来源库标为草稿
    'kind_not_supported'               -- 本快照未处理的反应类型
  )),
  detail        text,                  -- 来源库原文，如"acetaminophen -> NAPQI"
  participant   text,                  -- 具体是哪个参与者
  PRIMARY KEY (id, source_db)
) PARTITION BY LIST (source_db);

CREATE INDEX ON reaction (snapshot_id, class);
CREATE INDEX ON reaction (snapshot_id, organ_uberon);
CREATE INDEX ON reaction_participant (entity_id);
CREATE INDEX ON reaction_gap (snapshot_id, pathway_id);

-- R3 / R4 的兜底，与 edge 同一套做法：提交时按表内最终状态检查
CREATE FUNCTION assert_reaction_valid(rid bigint, src text) RETURNS void AS $$
DECLARE
  t evidence_tier;
BEGIN
  SELECT tier INTO t FROM reaction WHERE id = rid AND source_db = src;
  IF NOT FOUND THEN
    RETURN;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM reaction_participant p
    WHERE p.reaction_id = rid AND p.source_db = src AND p.role IN ('substrate','product')
  ) THEN
    RAISE EXCEPTION 'reaction % has no substrate or product (violates R4)', rid
      USING ERRCODE = 'check_violation';
  END IF;
  IF t IN ('A','B','C') AND NOT EXISTS (
    SELECT 1 FROM reaction_evidence e WHERE e.reaction_id = rid AND e.source_db = src
  ) THEN
    RAISE EXCEPTION 'reaction % is tier % but has no evidence (violates R3)', rid, t
      USING ERRCODE = 'check_violation';
  END IF;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_reaction_valid() RETURNS trigger AS $$
BEGIN
  PERFORM assert_reaction_valid(NEW.id, NEW.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_reaction_child_removed() RETURNS trigger AS $$
BEGIN
  PERFORM assert_reaction_valid(OLD.reaction_id, OLD.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER reaction_valid_check
  AFTER INSERT OR UPDATE ON reaction
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_reaction_valid();
CREATE CONSTRAINT TRIGGER reaction_participant_removed_check
  AFTER DELETE OR UPDATE ON reaction_participant
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_reaction_child_removed();
CREATE CONSTRAINT TRIGGER reaction_evidence_removed_check
  AFTER DELETE OR UPDATE ON reaction_evidence
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_reaction_child_removed();

-- 各来源的分区。新增来源时在此追加一组，并在 DATA_SOURCES.md 记下许可
CREATE TABLE reaction_pharmgkb             PARTITION OF reaction             FOR VALUES IN ('pharmgkb');
CREATE TABLE reaction_participant_pharmgkb PARTITION OF reaction_participant FOR VALUES IN ('pharmgkb');
CREATE TABLE reaction_evidence_pharmgkb    PARTITION OF reaction_evidence    FOR VALUES IN ('pharmgkb');
CREATE TABLE reaction_gap_pharmgkb         PARTITION OF reaction_gap         FOR VALUES IN ('pharmgkb');

CREATE TABLE reaction_reactome             PARTITION OF reaction             FOR VALUES IN ('reactome');
CREATE TABLE reaction_participant_reactome PARTITION OF reaction_participant FOR VALUES IN ('reactome');
CREATE TABLE reaction_evidence_reactome    PARTITION OF reaction_evidence    FOR VALUES IN ('reactome');
CREATE TABLE reaction_gap_reactome         PARTITION OF reaction_gap         FOR VALUES IN ('reactome');

-- 同一对分子在不同通路类别下可以各有一条边（如药效与代谢），原约束会把它们挤成一条
ALTER TABLE edge DROP CONSTRAINT edge_snapshot_id_source_entity_target_entity_interaction_key;
ALTER TABLE edge ADD CONSTRAINT edge_unique_per_class
  UNIQUE (snapshot_id, source_entity, target_entity, interaction, class);

COMMIT;
