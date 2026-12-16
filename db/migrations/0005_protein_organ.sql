-- 0005 — 蛋白所在器官（T5）。人工整理，只能是 C 级，与数据库策展的内容分表存放
BEGIN;

CREATE TABLE protein_organ (
  entity_id        bigint NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
  organ_uberon     text NOT NULL CHECK (organ_uberon ~ '^UBERON:[0-9]{7}$'),
  pmids            text[] NOT NULL CHECK (cardinality(pmids) > 0),
  source_db        text NOT NULL DEFAULT 'manual_curation' CHECK (source_db = 'manual_curation'),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),
  tier             evidence_tier NOT NULL DEFAULT 'C' CHECK (tier = 'C'),
  reviewed_on      date NOT NULL,
  PRIMARY KEY (entity_id, organ_uberon)
);
COMMENT ON TABLE protein_organ IS
  '该蛋白在此器官有表达；不表示药物在此器官起效。一个蛋白可有多个器官，作用关系仍只有一条';

COMMIT;
