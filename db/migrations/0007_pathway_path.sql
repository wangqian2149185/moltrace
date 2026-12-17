-- 0007 — 反应在来源库通路层级中的位置（M2 · P7）
-- 用于界面上的"这一步属于哪条大通路"，以及未命中通路的灰显。
-- 存的是来源库自己的层级，从最顶层到直接所属，不做任何归并或改写。
BEGIN;

ALTER TABLE reaction
  ADD COLUMN pathway_path text[] NOT NULL DEFAULT '{}';
COMMENT ON COLUMN reaction.pathway_path IS
  '来源库通路层级，顶层在前，直接所属在后；来源库没有层级时为空数组';

COMMIT;
