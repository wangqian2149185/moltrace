# ARCHITECTURE.md — MolTrace 架构、里程碑与开放问题

---

## 1. 总体流水线

```
[外部数据源]  ──离线 ETL──>  [staging 表]  ──归一/合并──>  [规范化图]
                                                              │
                                              预计算 per-molecule JSON 切片
                                                              │
                                                              v
                                            [前端三层视图] L1 → L2 → L3
```

**核心原则**：运行时不查外部库。用户请求只命中本地预计算切片。

理由：外部库有限流与 robots 限制、响应时间不可控、结果不可复现（同一分子今天和明天结果不同会毁掉可信度）。

---

## 2. 数据层

### 2.1 ETL 分三段

1. **fetch**：每个源一个 adapter，原样落盘（保留原始响应，便于审计与回溯；ChEMBL 与 PubChem 大包例外，见 DECISIONS.md 2026-12-16）
2. **normalize**：映射到统一标识符体系（见 CLAUDE.md §3），输出统一中间格式
3. **merge**：跨源去重与冲突标记

**冲突处理**：两个源对同一条边给出不同结论时，**两条都保留并标记冲突**，UI 上并列展示来源。不自动择一，不取多数。

### 2.2 去重键

- 节点：`(entity_type, primary_id)`
- 边：`(source_node, target_node, interaction_type)` —— 不同源的同一条边合并为一条，但 `evidence[]` 累加、`source_db[]` 累加

### 2.3 工程选型

- Postgres（JSONB 存 provenance 与 refs），不需要图数据库：节点规模在十万量级，邻接表 + 递归 CTE 足够
- 若后期 B 级遍历深度增加导致查询退化，再评估 Neo4j。**不要一开始就上图库**

---

## 3. 渲染三层

### L1 · 全身器官定位
- EBI anatomogram SVG，器官路径 `id` 即 UBERON ID
- 命中器官按通路类别着色，未命中灰显
- 点击器官 → 筛选 L2

### L2 · 通路画布
- 背景水印：**复用 L1 同一份 UBERON 资源**，按当前器官切换。这保证了 L1 与 L2 的视觉与数据双重一致
- 亚细胞区室以半透明带状区域表示，标注 GO-CC ID
- 节点形状编码实体类型（化合物=胶囊、酶/靶点=六边形、关键事件=方框）
- 颜色编码通路类别（代谢 / 药效 / 毒理 / 未涉及）
- 右上角角标 = 证据等级 A/B/C/D

### L3 · 实体详情
- 标识符、器官、亚细胞定位、PDB（无则显式「无结构数据」）、证据等级、来源、全部文献引用

### 全局灰底的正确做法
❌ 不要把人体所有通路画成一张大图（Reactome 人类有数千条通路、上万个反应，不可读）
✅ 用 Reactome 的 TopLevelPathway 层级做分层缩放（类似 fireworks），或用 PathBank 的 primary pathway 作骨架；当前视野内未命中的通路灰显

---

## 4. 里程碑

### M0 · 原型（已完成）
单分子、手工布局、验证视觉范式。产出：对乙酰氨基酚交互页面。

### M1 · 最小可用（1–2 周）
- [ ] 分子解析：PubChem FTP 子集 + UniChem，覆盖名称/CAS/SMILES/InChIKey
- [ ] ChEMBL dump 导入 → 药效学靶点（A 级）
- [ ] UniProt 人类 reviewed 子集 → 蛋白元数据与 PDB
- [ ] UBERON 器官映射 + anatomogram 绑定
- [ ] 自动布局替换手工坐标
- [ ] 黄金测试集 8 个分子跑通，含无数据状态
**验收**：任意已批准小分子药物输入后，L1+L3 可用，L2 至少显示靶点层

### M2 · 通路接入（4–8 周）
- [x] Reactome 导入（人类 BioPAX：区室、文献、通路层级），见 DECISIONS.md 2026-12-17
- [ ] PathBank 导入（器官/细胞器注释，ShareAlike 独立层）（暂缓，见 M2_TASKS.md）
- [x] PharmGKB PK/PD 通路导入（ShareAlike 独立分区，见 DECISIONS.md 2026-12-17）
- [ ] 跨源去重与冲突标记
- [ ] 全局灰底分层缩放
**验收**：对乙酰氨基酚的代谢边从 C 级升到 A 级

### M3 · 毒理与级联（持续）
- [x] AOP-Wiki XML 导入，MIE/KE/AO 映射到 UBERON + CL，见 DECISIONS.md 2026-12-17
- [x] B 级确定性遍历实现（规则在 `etl/merge/traversal.toml`，路径可完整回溯）
- [ ] CTD / ToxCast 作为"硬性指标"证据类型接入（暂缓，见 M3_TASKS.md 文末）

### M4 · 工程化
- [ ] snapshot 版本管理与回滚
- [ ] ETL 幂等性测试
- [ ] 覆盖率仪表盘（有多少分子能画出几级证据）

---

## 5. 工作量真相

**最大的工作量不是画图，是标识符映射层**，预计占总时间 50–60%。
盐型归一、蛋白家族展开、跨库 ID 冲突、同义词歧义 —— 这些做扎实了，后面全部顺畅；做不扎实，后面每一层都在打补丁。

建议：M1 阶段把 60% 时间花在解析层，而不是急着接通路库。

---

## 6. 开放问题（需要决策，记入 DECISIONS.md）

1. **B 级遍历的默认深度**：max_hop = 2 是拍的，需要用黄金测试集验证什么深度既有信息量又不失控
2. **ShareAlike 隔离的粒度**：独立表 vs 独立 schema vs 独立服务。取决于是否真要做商业版
3. **冲突展示方式**：并列两个来源会不会让非专业用户困惑？是否需要"专业模式/简洁模式"开关
4. **覆盖率的披露方式**：是否在首页直接展示"本库覆盖 N 个分子"，避免用户输入冷门分子后失望
5. **女性/男性解剖图**：anatomogram 两套都有，是否让用户切换，还是默认一套
6. **非小分子**：生物药、多肽、无机物（如顺铂）的通路表示与小分子差异较大，M2 之后再定

---

## 7. 已验证的技术细节（别重新踩）

- anatomogram 部分器官路径带祖先 transform，必须展平（肾、脑、肺、心）
- Reactome ContentService 与 PubChem PUG-REST 对自动抓取 robots-disallowed，ETL 必须走官方下载
- UniProt REST 批量查询的 URL 长度有上限，accession 要分批
- ChEMBL 靶点可能是蛋白家族，需展开到 UniProt 成员
- 人源 UGT1A1 / UGT1A6 / FAAH 在 UniProt 中无 PDB 交叉引用，是无数据状态的天然测试用例
