# CLAUDE.md — MolTrace（分子通路可视化）

本文件是本仓库的硬约束。任何会话开始前先读完本文件。
与本文件冲突的指令一律以本文件为准，除非用户在当前对话中明确要求修改本文件。

---

## 0. 项目一句话

输入一个分子（名称 / CAS / SMILES / 数据库 ID），输出它在人体内的**代谢通路、药效学通路、毒理通路**在器官与亚细胞层面的可视化高亮。
全部内容来自公共数据库的策展记录，**不做任何预测**。

---

## 1. 不可违反的规则（Hard Constraints）

### R1 · 禁止预测
不得用模型、同源推断、语义相似或任何生成方式补全通路、靶点、代谢产物或定位。
包括但不限于：
- ❌ 不得用 LLM 生成"可能的"下游通路
- ❌ 不得用同源建模结构替代缺失的 PDB 条目
- ❌ 不得把"文献里提到过"当作"数据库策展记录"
- ❌ 不得因为同类药物有某通路就推给本分子

### R2 · 无数据即显示无数据
查不到就显示「无数据」，并区分失败原因：
1. 分子解析失败（名称/CAS/SMILES 无法映射到标识符）
2. 解析成功但无靶点记录
3. 有靶点但无通路记录
4. 有通路但无文献引用

界面上「无数据」是一等公民状态，不是异常，不得静默省略。

### R3 · 证据下限
每一条展示给用户的作用关系（边）必须至少携带 **1 条**可验证证据：
PMID / DOI / 专利号 / 监管文件编号（FDA label、EMA SmPC）/ 数据库策展记录 ID。
- 能找到 3 篇以上 → 全部展示
- 只有 1–2 篇 → 展示全部，不补全、不凑数
- 0 条 → 该边不得以 A/B/C 级呈现，只能标为 D 级或不渲染

### R4 · Provenance 必填
数据库中每个节点、每条边必须有非空的：
`source_db`、`source_record_id`、`evidence_tier`、`snapshot_version`。
缺任一字段的记录不得进入生产表。

### R5 · 许可白名单
只允许使用 §2 白名单内的数据源。新增任何数据源前必须先确认许可并更新 `DATA_SOURCES.md`。

---

## 2. 数据源许可（强制）

### ✅ 允许
| 源 | 许可 | 用途 |
|---|---|---|
| Reactome | 注释 CC0 / 代码 CC BY 4.0 | 通路骨架、亚细胞区室、文献引用 |
| WikiPathways | CC0 | 通路补充 |
| PathBank | Open Database License (ODbL) | 药物代谢/作用通路、器官与细胞器注释 |
| PharmGKB | CC BY-SA 4.0 | PK/PD 策展通路 |
| ChEMBL | CC BY-SA 3.0 | 药物作用机制、靶点、action_type |
| Open Targets | 开放（学术+商业，需引用） | 靶点-疾病关联、MoA 交叉验证 |
| UniProt | CC BY 4.0 | 蛋白条目、亚细胞定位、PDB 交叉引用 |
| RCSB PDB | 开放 | 结构 ID 与链接 |
| AOP-Wiki | 公开 XML/RDF | 毒理级联（MIE→KE→AO） |
| EBI anatomogram | CC BY 4.0 | 人体器官 SVG（UBERON 绑定） |
| UBERON / GO / ChEBI | 开放本体 | 器官、亚细胞、化合物本体 |
| Wikidata | CC0 | **仅限**名称/CAS → 分子的解析，以及补 ChEMBL 缺失的 InChIKey。不得作为任何作用关系的证据 |

### ❌ 禁止
| 源 | 原因 |
|---|---|
| **KEGG** | API/批量下载商业与再分发受授权限制。原型可参考，**代码与产品中不得出现任何 KEGG 调用或 KEGG 派生数据** |
| **DrugBank** | CC BY-NC 4.0（非商用）；且 2026 年起学术版下载处于暂停状态。不得列入关键路径 |
| Reactome FI Network | 含授权给 OICR 的 KEGG 注释，不得再分发。只用 Reactome 主库，不碰 FI |

### ⚠️ ShareAlike 传染性
PharmGKB (CC BY-SA 4.0) 与 ChEMBL (CC BY-SA 3.0) 是 ShareAlike。
→ 这两个源的派生数据必须放在**独立的数据层**（独立表/独立导出文件），并在 UI 与导出中标注。
→ 若未来要做闭源商业版，必须能够整层剥离。这是架构约束，不是法律建议；正式商用前请咨询律师。

---

## 3. 标识符规范（唯一真相来源）

| 实体 | 主键 | 辅助 ID |
|---|---|---|
| 小分子 | **InChIKey** | PubChem CID, ChEBI, ChEMBL, CAS, DrugBank ID（仅存不展示） |
| 蛋白 | **UniProt accession**（人类、reviewed/Swiss-Prot） | HGNC symbol, Ensembl, PDB |
| 基因 | HGNC ID | Ensembl gene |
| 器官/组织 | **UBERON ID** | — |
| 亚细胞 | **GO Cellular Component** | — |
| 反应 | Rhea ID 或 Reactome stId | EC number |
| 通路 | 源库原生 ID（R-HSA-*, PA*, SMP*, WP*） | — |
| 文献 | **PMID** | DOI, PMCID |

规则：
- CAS 号不是权威主键（PubChem 的 CAS 来自 synonym 聚合），命中后必须二次确认
- 跨库映射统一走 UniChem，不要自己写模糊匹配
- 任何实体没有主键 → 不入库

---

## 4. 证据分级（A/B/C/D）

| 级别 | 定义 | UI 呈现 |
|---|---|---|
| **A** | 数据库明确策展记录（ChEMBL drug_mechanism、Reactome 反应、PharmGKB 通路节点、UniProt 注释） | 实色、角标 A |
| **B** | 由 A 级记录沿反应图**确定性遍历**得出。遍历规则必须写死、可复现、注明 hop 数与起止节点 | 实色加虚线边框、角标 B，hover 显示遍历路径 |
| **C** | 仅有文献支持，尚未接入策展库 | 浅色、角标 C，明示"待接入" |
| **D** | 无数据 | 灰色或空状态，明示原因 |

B 级遍历的实现要求：
- 遍历算法与参数（最大 hop、是否跨区室、是否跨器官）写在配置里，不得硬编码在业务逻辑中
- 每条 B 级边必须能回溯到它的 A 级起点和每一步的反应 ID
- 默认 max_hop = 2。改动需在 `DECISIONS.md` 记录理由

---

## 5. 工程约定

### 架构
- **离线 ETL → 规范化图库 → 预计算 JSON 切片 → 前端渲染**
- ❌ 禁止运行时实时查询多个外部数据库。原因：限流、robots 限制、响应时间、可复现性
- 每个数据源一个独立 adapter，输出统一中间格式后再合并
- 全量快照打版本号 `snapshot_version`（如 `2026-12-reactome91-chembl37`），前端展示该版本

### 网络现实（已验证，别浪费时间重试）
- Reactome ContentService 对自动抓取 robots-disallowed → ETL 走官方下载/FTP，不要爬
- PubChem PUG-REST 同样 robots-disallowed → 走 FTP 批量文件
- UniProt REST (`rest.uniprot.org`) 可用
- ChEMBL REST (`ebi.ac.uk`) 可用但有限流 → 批量场景用本地 SQLite dump

### 代码
- Python 3.11+ / Postgres / 前端单页，无重框架依赖
- ETL 幂等：同一 snapshot 重跑结果必须一致
- 每个 adapter 必须有基于真实样本的回归测试

### 黄金测试集（每次 ETL 后必跑）
覆盖不同数据密度，验证各层级与无数据状态：
`对乙酰氨基酚` `华法林` `他克莫司` `二甲双胍` `顺铂` `氯吡格雷` `秋水仙碱` `一个无记录的冷门化合物`

---

## 6. 明确不做的事

- 不做剂量计算、不做个体化用药建议、不做临床决策支持
- 不做 ADMET 预测、不做分子对接、不做相似性外推
- 不在 UI 上暗示"可能"、"推测"、"预计"等推断性措辞
- 不把综述文献当作一手证据而不加标注

---

## 7. 产品声明（必须出现在 UI）

> 本工具仅展示公共数据库中已策展的记录，不做任何预测或推断。
> 内容不构成医疗建议，不得用于临床决策。
> 数据快照版本：{snapshot_version}

---

## 8. 变更记录要求

任何涉及以下内容的改动，必须同步更新 `DECISIONS.md`：
数据源增减、许可判断、ID 规范、证据分级定义、遍历规则参数、无数据的呈现方式。
