-- 0008 — 毒理级联（M3 · P2）
--
-- edge 是"分子 → 蛋白"，reaction 是"底物 → 产物，某酶催化"。毒理级联是第三种拓扑：
-- 节点是事件（分子 / 细胞 / 组织 / 器官 / 个体 / 群体层级），边是"上游事件导致下游事件"。
-- 事件不是实体，它没有 InChIKey 也没有 UniProt 号，所以不塞进 entity，另立一张表。
--
-- 许可隔离（DECISIONS.md 2026-12-17）：与 0006 同样按 source_db 分区。
-- AOP-Wiki 的许可是逐条 AOP 的，BY-SA 与 Open for adoption 入库，All rights reserved 不入库，
-- 两者都带 ShareAlike 传染性，故 share_alike 默认为真。
--
-- 来源实测（DATA_SOURCES.md §4）：
-- - adjacency 与证据强度挂在"AOP 与 KER 的归属关系"上，不在 KER 自身，故放在 tox_aop_relation
-- - KER 自身的 weight-of-evidence 是自由 HTML 正文，不是可取值的字段，只原样留在 note 里

BEGIN;

CREATE TYPE tox_level AS ENUM
  ('Molecular','Cellular','Tissue','Organ','Individual','Population');

-- 关键事件（KE）。不良结局（AO）与分子起始事件（MIE）也是 KE，角色由 tox_aop_member 给出
CREATE TABLE tox_event (
  id               bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  source_db        text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),  -- AOP-Wiki 事件编号
  title            text NOT NULL CHECK (btrim(title) <> ''),
  level            tox_level NOT NULL,
  organ_uberon     text CHECK (organ_uberon ~ '^UBERON:[0-9]{7}$'),
  organ_basis      text CHECK (organ_basis IN ('source', 'cell_type_ontology')),
  cell_type_cl     text CHECK (cell_type_cl ~ '^CL:[0-9]{7}$'),
  cell_type_raw    text,                  -- 来源库原文，映射不到时也要留下
  tier             evidence_tier NOT NULL,
  share_alike      boolean NOT NULL DEFAULT true,
  url              text,
  PRIMARY KEY (id, source_db),
  UNIQUE (snapshot_id, source_db, source_record_id),
  CONSTRAINT tox_event_organ_needs_basis CHECK ((organ_uberon IS NULL) = (organ_basis IS NULL))
) PARTITION BY LIST (source_db);
COMMENT ON TABLE tox_event IS
  '毒理级联的事件节点。级联顺序由 tox_relation 给出，层级只是标注，不代表顺序';

-- 事件涉及的实体（KE 的 biological-object，如某个蛋白）。映射不到主键的不入此表，记入 tox_gap
CREATE TABLE tox_event_entity (
  event_id    bigint NOT NULL,
  source_db   text NOT NULL,
  entity_id   bigint NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
  role        text NOT NULL CHECK (role IN ('object')),
  source_term text NOT NULL CHECK (btrim(source_term) <> ''),  -- 来源库原本体号，如 PR:000001234
  PRIMARY KEY (event_id, source_db, entity_id, role),
  FOREIGN KEY (event_id, source_db) REFERENCES tox_event(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

-- 关键事件关系（KER）：上游事件 → 下游事件。方向是来源库策展的，不作因果推断
CREATE TABLE tox_relation (
  id                bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id       text NOT NULL REFERENCES snapshot(id),
  source_db         text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id  text NOT NULL CHECK (btrim(source_record_id) <> ''),
  upstream_event    bigint NOT NULL,
  downstream_event  bigint NOT NULL,
  tier              evidence_tier NOT NULL,
  share_alike       boolean NOT NULL DEFAULT true,
  note              text,                 -- 来源库的 weight-of-evidence 正文，原样保留
  url               text,
  PRIMARY KEY (id, source_db),
  UNIQUE (snapshot_id, source_db, source_record_id),
  CONSTRAINT tox_relation_not_self CHECK (upstream_event <> downstream_event),
  FOREIGN KEY (upstream_event, source_db)   REFERENCES tox_event(id, source_db) ON DELETE CASCADE,
  FOREIGN KEY (downstream_event, source_db) REFERENCES tox_event(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

-- 一条 AOP：从分子起始事件到不良结局的一条策展级联
CREATE TABLE tox_aop (
  id               bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  source_db        text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),
  title            text NOT NULL CHECK (btrim(title) <> ''),
  -- 许可逐条判断。All rights reserved 不入库，所以这里只允许两种取值
  licence          text NOT NULL CHECK (licence IN ('BY-SA', 'Open for adoption')),
  -- 人类适用性的依据。来源库的物种字段是自由文本，必须写明凭什么认定适用于人
  human_basis      text NOT NULL CHECK (human_basis IN (
    'ncbi_taxon_9606',      -- 物种术语的 source-id 是 NCBI 9606
    'curated_species_term'  -- 来源库的受控毒理物种表（WCS_9606）
  )),
  tier             evidence_tier NOT NULL,
  share_alike      boolean NOT NULL DEFAULT true,
  url              text,
  PRIMARY KEY (id, source_db),
  UNIQUE (snapshot_id, source_db, source_record_id)
) PARTITION BY LIST (source_db);
COMMENT ON COLUMN tox_aop.human_basis IS
  '只收明确适用于人类的 AOP；跨物种外推属 R1 禁止的预测，其余记入 tox_gap';

CREATE TABLE tox_aop_member (
  aop_id    bigint NOT NULL,
  source_db text NOT NULL,
  event_id  bigint NOT NULL,
  role      text NOT NULL CHECK (role IN ('mie','ke','ao')),
  PRIMARY KEY (aop_id, source_db, event_id, role),
  FOREIGN KEY (aop_id, source_db)   REFERENCES tox_aop(id, source_db) ON DELETE CASCADE,
  FOREIGN KEY (event_id, source_db) REFERENCES tox_event(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

-- AOP 与 KER 的归属。adjacency 与证据强度是来源库挂在这一层的，原值保留，不折算成 A/B/C/D
CREATE TABLE tox_aop_relation (
  aop_id      bigint NOT NULL,
  source_db   text NOT NULL,
  relation_id bigint NOT NULL,
  adjacency   text NOT NULL CHECK (adjacency IN ('adjacent','non-adjacent')),
  evidence    text NOT NULL CHECK (evidence IN ('High','Moderate','Low','Not Specified')),
  PRIMARY KEY (aop_id, source_db, relation_id),
  FOREIGN KEY (aop_id, source_db)      REFERENCES tox_aop(id, source_db) ON DELETE CASCADE,
  FOREIGN KEY (relation_id, source_db) REFERENCES tox_relation(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);

-- 分子 → AOP 的入口。只在来源库化学物节点自带的 InChIKey 精确命中时建立，不按应激源名字匹配
CREATE TABLE tox_aop_stressor (
  aop_id        bigint NOT NULL,
  source_db     text NOT NULL,
  entity_id     bigint NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
  stressor_id   text NOT NULL CHECK (btrim(stressor_id) <> ''),    -- 来源库应激源编号
  stressor_name text NOT NULL CHECK (btrim(stressor_name) <> ''),  -- 来源库原名
  match_basis   text NOT NULL CHECK (match_basis IN ('inchikey')),
  PRIMARY KEY (aop_id, source_db, entity_id, stressor_id),
  FOREIGN KEY (aop_id, source_db) REFERENCES tox_aop(id, source_db) ON DELETE CASCADE
) PARTITION BY LIST (source_db);
COMMENT ON TABLE tox_aop_stressor IS
  '来源库把该化学物列为此 AOP 的潜在应激源。这是"来源库的归类"，不是"该分子导致该结局"';

-- 事件、关系、AOP 的证据。R3 的下限：A/B/C 级必须至少一条
CREATE TABLE tox_evidence (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  source_db   text NOT NULL CHECK (btrim(source_db) <> ''),
  object_kind text NOT NULL CHECK (object_kind IN ('event','relation','aop')),
  object_id   bigint NOT NULL,
  kind        ref_type NOT NULL,
  ref_id      text NOT NULL CHECK (btrim(ref_id) <> ''),
  from_db     text NOT NULL CHECK (btrim(from_db) <> ''),
  url         text,
  PRIMARY KEY (id, source_db),
  UNIQUE (source_db, object_kind, object_id, kind, ref_id)
) PARTITION BY LIST (source_db);

-- 来源库有，但画不出来。原因必须留下（R2）
CREATE TABLE tox_gap (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  snapshot_id text NOT NULL REFERENCES snapshot(id),
  source_db   text NOT NULL CHECK (btrim(source_db) <> ''),
  aop_id      text,                  -- 来源库 AOP 编号
  aop_title   text,
  reason      text NOT NULL CHECK (reason IN (
    'licence_all_rights_reserved',   -- 该条 AOP 保留所有权利，不得再分发
    'species_not_human',             -- 没有任何人类适用性声明
    'species_free_text_only',        -- 只有自由文本提到人，没有本体编号
    'no_stressor',                   -- 整条 AOP 没挂任何应激源，接不上分子
    'stressor_without_chemical',     -- 应激源没有化学物节点
    'chemical_without_inchikey',     -- 化学物没有 InChIKey
    'chemical_not_in_snapshot',      -- 有 InChIKey，但本快照未收录该分子
    'event_without_level',           -- 事件没有生物组织层级
    'relation_dangling',             -- 关系的上下游事件缺失
    'no_evidence'                    -- 没有任何可验证证据（R3）
  )),
  detail      text,
  PRIMARY KEY (id, source_db)
) PARTITION BY LIST (source_db);

CREATE INDEX ON tox_event (snapshot_id, organ_uberon);
CREATE INDEX ON tox_event (snapshot_id, level);
CREATE INDEX ON tox_event_entity (entity_id);
CREATE INDEX ON tox_relation (snapshot_id, upstream_event);
CREATE INDEX ON tox_relation (snapshot_id, downstream_event);
CREATE INDEX ON tox_aop_stressor (entity_id);
CREATE INDEX ON tox_gap (snapshot_id, reason);

-- R3 / R4 的兜底，做法同 0006：提交时按表内最终状态检查
CREATE FUNCTION assert_tox_valid(obj_kind text, oid bigint, src text) RETURNS void AS $$
DECLARE
  t evidence_tier;
BEGIN
  IF obj_kind = 'relation' THEN
    SELECT tier INTO t FROM tox_relation WHERE id = oid AND source_db = src;
  ELSIF obj_kind = 'event' THEN
    SELECT tier INTO t FROM tox_event WHERE id = oid AND source_db = src;
  ELSE
    SELECT tier INTO t FROM tox_aop WHERE id = oid AND source_db = src;
  END IF;
  IF NOT FOUND THEN
    RETURN;
  END IF;
  IF obj_kind = 'aop' AND NOT EXISTS (
    SELECT 1 FROM tox_aop_member m WHERE m.aop_id = oid AND m.source_db = src AND m.role = 'mie'
  ) THEN
    RAISE EXCEPTION 'aop % has no molecular initiating event (violates R4)', oid
      USING ERRCODE = 'check_violation';
  END IF;
  IF t IN ('A','B','C') AND NOT EXISTS (
    SELECT 1 FROM tox_evidence e
    WHERE e.object_kind = obj_kind AND e.object_id = oid AND e.source_db = src
  ) THEN
    RAISE EXCEPTION '% % is tier % but has no evidence (violates R3)', obj_kind, oid, t
      USING ERRCODE = 'check_violation';
  END IF;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_tox_event_valid() RETURNS trigger AS $$
BEGIN
  PERFORM assert_tox_valid('event', NEW.id, NEW.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_tox_relation_valid() RETURNS trigger AS $$
BEGIN
  PERFORM assert_tox_valid('relation', NEW.id, NEW.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_tox_aop_valid() RETURNS trigger AS $$
BEGIN
  PERFORM assert_tox_valid('aop', NEW.id, NEW.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_tox_evidence_removed() RETURNS trigger AS $$
BEGIN
  PERFORM assert_tox_valid(OLD.object_kind, OLD.object_id, OLD.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_tox_member_removed() RETURNS trigger AS $$
BEGIN
  PERFORM assert_tox_valid('aop', OLD.aop_id, OLD.source_db);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER tox_event_valid_check
  AFTER INSERT OR UPDATE ON tox_event
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_tox_event_valid();
CREATE CONSTRAINT TRIGGER tox_relation_valid_check
  AFTER INSERT OR UPDATE ON tox_relation
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_tox_relation_valid();
CREATE CONSTRAINT TRIGGER tox_aop_valid_check
  AFTER INSERT OR UPDATE ON tox_aop
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_tox_aop_valid();
CREATE CONSTRAINT TRIGGER tox_evidence_removed_check
  AFTER DELETE OR UPDATE ON tox_evidence
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_tox_evidence_removed();
CREATE CONSTRAINT TRIGGER tox_member_removed_check
  AFTER DELETE OR UPDATE ON tox_aop_member
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_tox_member_removed();

-- 来源分区。新增来源时在此追加一组，并在 DATA_SOURCES.md 记下许可
CREATE TABLE tox_event_aopwiki        PARTITION OF tox_event        FOR VALUES IN ('aopwiki');
CREATE TABLE tox_event_entity_aopwiki PARTITION OF tox_event_entity FOR VALUES IN ('aopwiki');
CREATE TABLE tox_relation_aopwiki     PARTITION OF tox_relation     FOR VALUES IN ('aopwiki');
CREATE TABLE tox_aop_aopwiki          PARTITION OF tox_aop          FOR VALUES IN ('aopwiki');
CREATE TABLE tox_aop_member_aopwiki   PARTITION OF tox_aop_member   FOR VALUES IN ('aopwiki');
CREATE TABLE tox_aop_relation_aopwiki PARTITION OF tox_aop_relation FOR VALUES IN ('aopwiki');
CREATE TABLE tox_aop_stressor_aopwiki PARTITION OF tox_aop_stressor FOR VALUES IN ('aopwiki');
CREATE TABLE tox_evidence_aopwiki     PARTITION OF tox_evidence     FOR VALUES IN ('aopwiki');
CREATE TABLE tox_gap_aopwiki          PARTITION OF tox_gap          FOR VALUES IN ('aopwiki');

COMMIT;
