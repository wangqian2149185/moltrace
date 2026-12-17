-- 0009 — 事件落到解剖图上的哪个器官，以及一个新的缺口原因（M3 · P3）
--
-- 来源库给的 UBERON 编号常常比解剖图的粒度细（「海马结构」「血浆」「呼吸道」），
-- 347 个带器官的事件里只有 122 个本身就是解剖图上的器官。
-- organ_uberon 保留来源库原样，display_organ 存沿本体上溯得到的展示器官，
-- 两者分开，免得把上溯结果写回去冒充来源库给的值。
BEGIN;

ALTER TABLE tox_event
  ADD COLUMN display_organ text CHECK (display_organ ~ '^UBERON:[0-9]{7}$');
COMMENT ON COLUMN tox_event.display_organ IS
  '沿 UBERON/CL 本体向上得到的解剖图器官；上溯不到为空，不代表来源库没给定位';

-- 事件的 biological-object 大多是 PRO 内部编号（PR:000xxxxxx），要靠 PRO 本体才能对到
-- UniProt，本快照没有收这个源。这类对不上的要有自己的原因，不能混进"没给定位"里。
ALTER TABLE tox_gap DROP CONSTRAINT tox_gap_reason_check;
ALTER TABLE tox_gap ADD CONSTRAINT tox_gap_reason_check CHECK (reason IN (
  'licence_all_rights_reserved',
  'species_not_human',
  'species_free_text_only',
  'no_stressor',
  'stressor_without_chemical',
  'chemical_without_inchikey',
  'chemical_not_in_snapshot',
  'event_without_level',
  'relation_dangling',
  'object_not_in_snapshot',
  'no_evidence'
));

COMMIT;
