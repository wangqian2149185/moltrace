-- 0001 — R3 / R4 的数据库级兜底
-- 补三个漏洞：
--   1. 边可以没有任何 edge_source（违反 R4）
--   2. provenance 字段可以是空字符串（NOT NULL 挡不住）
--   3. 插边之后再删掉证据/来源，原触发器不会重新检查（违反 R3 / R4）
-- 新库由 schema.sql 末尾引入；已有库单独执行一次：
--   psql moltrace -v ON_ERROR_STOP=1 -f db/migrations/0001_provenance_guards.sql

BEGIN;

ALTER TABLE snapshot
  ADD CONSTRAINT snapshot_id_nonempty CHECK (btrim(id) <> '');
ALTER TABLE entity
  ADD CONSTRAINT entity_provenance_nonempty
  CHECK (btrim(primary_id) <> '' AND btrim(source_db) <> '' AND btrim(source_record_id) <> '');
ALTER TABLE edge_source
  ADD CONSTRAINT edge_source_provenance_nonempty
  CHECK (btrim(source_db) <> '' AND btrim(source_record_id) <> '');
ALTER TABLE evidence
  ADD CONSTRAINT evidence_ref_nonempty
  CHECK (btrim(ref_id) <> '' AND btrim(from_db) <> '');

DROP TRIGGER edge_evidence_check ON edge;
DROP FUNCTION check_edge_evidence();

-- 提交时按表内最终状态检查；边已被删除则无需检查
CREATE FUNCTION assert_edge_valid(eid bigint) RETURNS void AS $$
DECLARE
  t evidence_tier;
BEGIN
  SELECT tier INTO t FROM edge WHERE id = eid;
  IF NOT FOUND THEN
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM edge_source WHERE edge_id = eid) THEN
    RAISE EXCEPTION 'edge % has no edge_source (violates R4)', eid
      USING ERRCODE = 'check_violation';
  END IF;
  IF t IN ('A','B','C') AND NOT EXISTS (SELECT 1 FROM evidence WHERE edge_id = eid) THEN
    RAISE EXCEPTION 'edge % is tier % but has no evidence (violates R3)', eid, t
      USING ERRCODE = 'check_violation';
  END IF;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_edge_valid() RETURNS trigger AS $$
BEGIN
  PERFORM assert_edge_valid(NEW.id);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION trg_edge_child_removed() RETURNS trigger AS $$
BEGIN
  PERFORM assert_edge_valid(OLD.edge_id);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

-- DEFERRED：允许同一事务内先插边，再插来源与证据
CREATE CONSTRAINT TRIGGER edge_valid_check
  AFTER INSERT OR UPDATE ON edge
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_edge_valid();
CREATE CONSTRAINT TRIGGER edge_source_removed_check
  AFTER DELETE OR UPDATE ON edge_source
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_edge_child_removed();
CREATE CONSTRAINT TRIGGER evidence_removed_check
  AFTER DELETE OR UPDATE ON evidence
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION trg_edge_child_removed();

COMMIT;
