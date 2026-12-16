-- 0003 — ChEMBL 机制（T3）

-- ADD VALUE 不能与使用它的语句同处一个事务，故放在 BEGIN 之外
ALTER TYPE ref_type ADD VALUE IF NOT EXISTS 'pmcid';

BEGIN;

-- 来源记录的原始语境。一条边可由多条来源记录支持，这些属性属于来源记录而不是边
ALTER TABLE edge_source
  ADD COLUMN target_id          text,     -- 来源库的靶点 ID，如 CHEMBL2094253
  ADD COLUMN target_name        text,
  ADD COLUMN target_type        text,     -- 来源库原词，如 PROTEIN FAMILY；非 SINGLE PROTEIN 即由展开得到
  ADD COLUMN target_members     integer,  -- 原始靶点的成员总数（含未能入库的成员）
  ADD COLUMN molecule_record_id text,     -- 记录原本挂在哪个形式上（可能是盐型）
  ADD COLUMN description        text,     -- mechanism_of_action 原文
  ADD COLUMN comment            text,     -- 策展备注原文，如"起作用的是代谢物 AM404"
  ADD COLUMN variant            text,     -- 仅对此突变型成立；NULL = 来源未限定
  ADD COLUMN direct_interaction boolean;

ALTER TABLE evidence ADD COLUMN url text;

-- 来源库有机制记录，但无法画成"分子 → 人类蛋白"的边。用于向用户说明原因（R2），不得静默丢弃
CREATE TABLE mechanism_gap (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  snapshot_id      text NOT NULL REFERENCES snapshot(id),
  inchikey         text NOT NULL,           -- 数据挂载的分子（母体）
  source_db        text NOT NULL CHECK (btrim(source_db) <> ''),
  source_record_id text NOT NULL CHECK (btrim(source_record_id) <> ''),
  reason           text NOT NULL CHECK (reason IN (
    'no_target_in_source',       -- 来源记录没有指明靶点
    'no_action_type',            -- 来源记录没有动作类型
    'target_not_human',          -- 靶点属于细菌、病毒等
    'target_not_protein',        -- 靶点是核酸、金属、小分子等
    'target_without_members',    -- 来源库未列出该靶点的组成蛋白
    'member_not_in_uniprot',     -- 成员不在 UniProt 人类 reviewed 集合内
    'member_is_homologue'        -- 来源库以同源蛋白代替，按 R1 不采用
  )),
  target_id        text,
  target_name      text,
  target_type      text,
  target_organism  text,
  description      text,
  member           text                     -- 仅 member_* 两类：具体成员
);
CREATE INDEX ON mechanism_gap (snapshot_id, inchikey);

COMMIT;
