-- 0004 — UniProt 亚细胞定位（T4）
BEGIN;

-- 每条 UniProt 定位注释一行，原文与依据保留。entity.cc_go 只汇总 basis = 'direct' 的定位，
-- 其余依据的定位只在本表，展示时必须连同依据一起显示，不得与直接证据混排
CREATE TABLE protein_location (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  entity_id   bigint NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
  sl_id       text,                          -- UniProt 词表 ID，如 SL-0097
  name        text,                          -- 词表原词
  cc_go       text[],                        -- 官方对照；{} = 词表未给出 GO
  topology    text,
  orientation text,
  molecule    text,                          -- 仅指某异构体或切割产物；NULL = 未限定
  note        text,                          -- 自由文本注释原文（此时 sl_id 为空）
  basis       text NOT NULL CHECK (basis IN (
    'direct',              -- 有实验或文献陈述支持（ECO:0000269 / 0000303）
    'by_similarity',       -- UniProt 依据同源蛋白注释（ECO:0000250）
    'curator_inference',   -- UniProt 策展人推断（ECO:0000305）
    'sequence_model',      -- 序列模型预测（ECO:0000255），按 R1 不作为定位展示
    'unspecified'          -- UniProt 未标明依据
  )),
  evidence    jsonb NOT NULL DEFAULT '[]',   -- [{"code","source","id"}] 原样
  CHECK ((sl_id IS NULL) = (name IS NULL) AND (sl_id IS NULL) = (cc_go IS NULL)),
  CHECK ((sl_id IS NULL) <> (note IS NULL))
);
CREATE INDEX ON protein_location (entity_id);

COMMENT ON COLUMN entity.cc_go IS
  '蛋白：有直接证据的亚细胞定位。NULL = 未查询，{} = 没有带 GO 编号的直接证据定位（其余见 protein_location）';

COMMIT;
