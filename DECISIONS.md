# DECISIONS.md — 决策日志

格式：日期 · 决策 · 理由 · 影响范围。只记已拍板的，开放问题放 ARCHITECTURE.md §6。

---

## 2026-12-16 · 不做任何预测，无数据即显示无数据
**理由**：同类工具的主要失败模式是覆盖率不足时用模型补全，产出"看起来很专业的编造"。一旦发生，整个工具的可信度归零，且用户无法分辨。
**影响**：全局。见 CLAUDE.md R1/R2。

## 2026-12-16 · 证据下限定为至少 1 条，不强制 3 条
**理由**：原设想每个作用需 ≥3 篇文献佐证，但大量数据库策展条目只有 1–2 条 PMID。强制凑够 3 条会迫使系统去自由检索补全，等于回到推测。
**决策**：有几条展示几条；0 条则不得以 A/B/C 级呈现。
**影响**：CLAUDE.md R3；UI 证据区。

## 2026-12-16 · 排除 KEGG 与 DrugBank
**理由**：KEGG 的 API/批量使用受授权限制；DrugBank 为 CC BY-NC 且 2026 年起学术下载暂停。
**影响**：数据源白名单；所有 adapter。

## 2026-12-16 · 离线 ETL，运行时不查外部库
**理由**：外部库限流、robots 限制（Reactome / PubChem 实测被挡）、响应不可控，且同一查询不同时间结果不同会破坏可复现性。
**影响**：架构全局。

## 2026-12-16 · 不画"一张全人体通路大图"
**理由**：Reactome 人类通路与反应规模远超单图可读上限。
**决策**：改为 TopLevelPathway 层级分层缩放 + 当前视野内未命中灰显。
**影响**：L2 渲染。

## 2026-12-16 · L1 与 L2 共用同一份 UBERON 解剖资源
**理由**：器官高亮与通路背景水印来自同一份 anatomogram SVG，保证视觉与数据双重一致，且免去手工映射。
**影响**：前端资源层。

## 2026-12-16 · ShareAlike 数据独立分层
**理由**：PharmGKB (CC BY-SA 4.0) 与 ChEMBL (CC BY-SA 3.0) 具传染性，未来若做闭源版本需整层剥离。
**决策**：这两源的派生数据存独立表/导出文件并标注 `share_alike = true`。
**影响**：schema.sql `edge_source.share_alike`。

## 2026-12-16 · 项目定名 MolTrace（中文：分子足迹）
**理由**：同时承载产品行为（追踪分子在体内的去向）与产品原则（证据可追溯）；不含任何预测暗示，与 R1 一致。
**待办**：正式对外前核查 GitHub / npm / PyPI / 域名占用，并在 PubMed 检索是否与已有数据库或工具重名。

## 2026-12-16 · T0 运行环境：Python 3.14 + Postgres 17
**理由**：CLAUDE.md 要求 Python 3.11+；本机为 3.14，所需依赖（含 rdkit 2026.9.3）均有现成 wheel。Postgres 17 为当前 Homebrew 稳定版。版本钉在 `requirements.txt`。
**影响**：开发与 CI 环境。

## 2026-12-16 · `snapshot.source_versions` 中 null = 本次未获取
**理由**：与 `entity.pdb_ids` 的 NULL/空数组语义保持一致（R2）：null 表示未查询/未获取，不得用其他快照的版本号顶替。fetch 成功后才写入 `{version, sha256, fetched_at}`。
**影响**：`etl/run_snapshot.py`；T1 fetch 层。

## 2026-12-16 · R3/R4 由数据库强制执行，覆盖所有证据等级与删除操作
**理由**：原 schema 只在写入边时检查证据。实测可以写入没有 `edge_source` 的边、来源字段为空字符串的实体，也可以在事后删掉 A 级边的全部证据。只靠 adapter 自觉，漏一次就会有无来源的记录进入生产表。
**决策**：
- 每条边（含 D 级）至少一条 `edge_source`；A/B/C 级边至少一条 `evidence`。提交时按最终状态检查，删除与更新同样触发。
- `primary_id`、`source_db`、`source_record_id`、`ref_id`、`from_db` 不得为空白字符串。
- schema 变更走 `db/migrations/`，由 `schema.sql` 末尾按序引入。
**影响**：`db/migrations/0001_provenance_guards.sql`；后续 adapter 须在同一事务内写入边、来源与证据。
