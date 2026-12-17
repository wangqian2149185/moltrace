# M1_TASKS.md — MolTrace M1 初始化任务清单

目标：任意已批准小分子药物 → L1 器官定位 + L3 实体详情可用，L2 至少显示靶点层，全部 A 级证据。
预计 1–2 周。按顺序执行，每步有验收标准，未通过不进入下一步。

> **时间分配提醒**：T2（解析层）应占本阶段 50–60% 的时间。
> 它做不扎实，后面每一层都在打补丁。不要急着跳到 T3。

---

## T0 · 仓库骨架

```
moltrace/
├── CLAUDE.md DATA_SOURCES.md ARCHITECTURE.md DECISIONS.md M1_TASKS.md README.md
├── dev.sh                      # 本地预览服务器
├── project-instructions.md     # 粘到桌面端 Projects 的 Instructions
├── db/
│   ├── schema.sql              # 已有
│   └── migrations/
├── etl/
│   ├── fetch/                  # 每源一个：原样落盘，不做转换
│   ├── normalize/              # 映射到统一标识符
│   ├── merge/                  # 跨源去重与冲突标记
│   └── run_snapshot.py         # 编排：fetch → normalize → merge → precompute
├── resolver/                   # 分子解析层（本阶段重点）
├── precompute/                 # per-molecule JSON 切片生成
├── web/
│   ├── index.html
│   └── assets/organs.json      # 已有，由 build_organs.py 生成
├── tests/
│   ├── golden/                 # 黄金分子集的期望输出快照
│   └── fixtures/               # 各源的真实样本响应
└── data/
    ├── raw/<snapshot_id>/      # fetch 产物，只读，不进 git
    └── slices/<snapshot_id>/   # 预计算切片
```

- [x] `.gitignore` 排除 `data/`、`*.db`、`.env`
- [x] Postgres 起库，`psql -f db/schema.sql`
- [x] Python 3.11+ venv，依赖：`psycopg[binary]` `httpx` `lxml` `pydantic` `pytest` `rdkit`
- [x] `run_snapshot.py --dry-run` 能跑通空流程并写出一条 snapshot 记录

**验收**：空库建成，snapshot 表有一条记录，CI 跑通 `pytest`（0 个测试也行）。

---

## T1 · 数据获取（fetch 层）

每个 fetch 脚本只做一件事：下载 + 校验 + 落盘到 `data/raw/<snapshot_id>/<source>/`，不做任何转换。

| 源 | 获取方式 | 大致体量 |
|---|---|---|
| ChEMBL | `ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/releases/chembl_37/`，取 MySQL dump，按表提取后删除原始包 | 2.1 GB |
| UniChem | `ftp.ebi.ac.uk/pub/databases/chembl/UniChem/data/wholeSourceMapping/src_id1/src1src22.txt.gz`（ChEMBL ↔ PubChem CID） | 23 MB |
| UniProt | 人类 reviewed 子集（Swiss-Prot, taxonomy 9606） | 数百 MB |
| PubChem | FTP `ftp.ncbi.nlm.nih.gov/pubchem/Compound/Extras/`，只取 `CID-Synonym-filtered`，筛选 ChEMBL 已收录分子后删除原始包 | 1.0 GB |
| UBERON | `purl.obolibrary.org/obo/uberon.obo` | 数十 MB |
| GO | `current.geneontology.org/ontology/go-basic.obo`（purl 地址 2026-12-16 实测 404） | 数十 MB |
| anatomogram | `npm pack @ebi-gene-expression-group/anatomogram` | ~5 MB |

> 路径与文件名在首次运行时核对一遍再写死；体量为量级参考。

- [x] 每个 fetch 记录下载时间、文件 sha256、源版本号，写入 `snapshot.source_versions`
- [x] 支持断点续传与"已存在则跳过"
- [x] ❌ 不要写任何爬虫。Reactome ContentService 与 PubChem PUG-REST 对自动抓取 robots-disallowed

**验收**：`run_snapshot.py --fetch-only` 从零跑通，`data/raw/` 下文件齐全且校验和匹配。

---

## T2 · 解析层 ⭐ 本阶段重点

输入：用户输入的任意字符串。输出：唯一的 compound primary_id（InChIKey）或明确的解析失败。

### T2.1 · 标准化入口
- [x] 判别输入类型：名称 / CAS / SMILES / InChI / InChIKey / 数据库 ID（CHEMBL*, CID 数字）
- [x] SMILES 经 RDKit 规范化 → 标准 InChIKey
- [x] 建 `synonym` 表（见下方 DDL），从 PubChem `CID-Synonym-filtered` 与 ChEMBL molecule_synonyms 灌入

```sql
CREATE TABLE synonym (
  snapshot_id text NOT NULL REFERENCES snapshot(id),
  term_norm   text NOT NULL,          -- 小写、去空格与标点后的检索键
  term_raw    text NOT NULL,
  compound_id text NOT NULL,          -- InChIKey
  source_db   text NOT NULL,
  is_cas      boolean NOT NULL DEFAULT false,
  PRIMARY KEY (snapshot_id, term_norm, compound_id, source_db)
);
CREATE INDEX ON synonym (snapshot_id, term_norm);
```

### T2.2 · 盐型与母体归一 ⚠️ 最容易出错的地方
- [x] 母体取 ChEMBL `molecule_hierarchy`。InChIKey 前 14 位只用于列候选，**不能**匹配盐型（见 DECISIONS.md）
- [x] 建立 `compound.parent_id` 指向母体；靶点与通路**一律挂在母体上**
- [x] UI 展示用户输入的具体盐型，但数据查询走母体
- [x] 测试：`氯吡格雷` vs `硫酸氢氯吡格雷` 必须解析到同一母体（英文名已通过；中文盐型名在现有数据源中无记录，Mason 已接受此缺口，提示用户改用 CAS 号）

### T2.3 · CAS 的特殊处理
- [x] CAS 命中后**必须二次确认**（PubChem 的 CAS 来自 synonym 聚合，非权威）
- [x] 一个 CAS 命中多个 CID 时 → 返回候选列表让用户选，**不要自动选第一个**

### T2.4 · 歧义与失败
- [x] 多个候选 → 返回候选列表 + 各自的来源依据
- [x] 零命中 → 返回解析失败，区分"格式无法识别"与"格式正确但库中无此分子"

**验收**（硬性，不通过不进 T3）：
- [x] 黄金集 8 个分子全部解析到正确 InChIKey
- [x] `对乙酰氨基酚` / `acetaminophen` / `paracetamol` / `APAP` / `103-90-2` / `CC(=O)Nc1ccc(O)cc1` / `CHEMBL112` / `1983` 全部命中同一条记录
- [x] 盐型测试通过（中文盐型名除外，缺口已接受，同上）
- [x] 构造 10 个无效输入，全部返回正确的失败类型，无一例外抛异常或静默返回空

---

## T3 · ChEMBL 机制 adapter（药效学，A 级）

- [x] 从 fetch 层提取的 `data/raw/<snapshot_id>/chembl/*.jsonl.gz` 读 `drug_mechanism` + `action_type` + `mechanism_refs`
- [x] 每条机制 → 一条 edge：`class='pharmacodynamics'`，`interaction` 直接取 `action_type`（受控词表，**不要自己造词**）
- [x] `mechanism_refs` → `evidence` 表（PubMed 为 kind='pmid'，其余类型的取舍见 DECISIONS.md）
- [x] `edge_source.share_alike = true`（ChEMBL 是 CC BY-SA 3.0）

### T3.1 · 蛋白家族展开 ⚠️
ChEMBL 的 `target_chembl_id` 可能指向**蛋白家族或复合物**，不是单个蛋白。

- [x] 读 `target_components` 把家族/复合物展开到具体 UniProt accession
- [x] 展开后的每条边保留"原始靶点是家族"的标记，UI 上归组显示（标记已入库，归组显示在 T7 做）
- [x] 测试：CHEMBL112 → CHEMBL2094253（Cyclooxygenase）必须展开为 PTGS1 (P23219) 与 PTGS2 (P35354) 两个节点

**验收**：对乙酰氨基酚产出 3 条机制、展开后 4 个蛋白节点、8 条 PMID 证据（按机制计；COX 的 5 篇展开后同时支持两条边，边级共 13 行），与 `tests/fixtures/chembl_CHEMBL112.json` 逐字段匹配。

---

## T4 · UniProt adapter（蛋白实体）

- [x] 人类 reviewed 条目 → entity（type='protein'，primary_id=accession）
- [x] `cc_subcellular_location` → `cc_go[]`（映射到 GO-CC ID；自由文本部分保留原文供 UI 显示）
- [x] `xref_pdb` → `pdb_ids[]`
- [x] ⚠️ **空数组表示"明确无结构数据"，与 NULL（未查询）严格区分**

**验收**：
- [x] P05181 (CYP2E1) 的 `pdb_ids` 含 6 条，亚细胞含内质网与线粒体双定位（两处均为 UniProt 依据大鼠同源蛋白注释，单独标注，见 DECISIONS.md）
- [x] P22309 / P19224 / O00519 的 `pdb_ids` 为空数组（不是 NULL），UI 显示「无结构数据」（数据已区分，界面在 T7 做）

---

## T5 · 器官映射与解剖资源

- [x] 复用 `prototype/build_organs.py`：抽取路径 + **展平祖先 transform** + 计算包围盒
- [x] ⚠️ 肾、脑、肺、心的路径带 matrix/translate，不展平会错位（已踩过）
- [x] 产出 `web/assets/organs.json`，纳入构建流程而非手工生成
- [x] 蛋白 → 器官映射：M1 先用一张**人工维护的小表**（CYP→肝、COX→多器官…），在表里标 `source='manual_curation'`、`tier='C'`
- [x] ⚠️ 这张表必须显式标注为人工策展，不得混入 A 级

**验收**：L1 器官高亮与 L2 水印来自同一份资源，切换器官时两者同步。（已通过；小表目前只有 CYP2E1、PTGS1、PTGS2，其余蛋白显示「无器官数据」）

---

## T6 · 预计算切片

- [x] 为每个有至少一条 A 级边的 compound 生成 `data/slices/<snapshot_id>/<inchikey>.json`
- [x] 切片 schema 与前端数据模型一一对应（直接复用原型里的 `DB` 结构）
- [x] 蛋白节点的器官为列表（可多个），器官筛选按"包含"判断；作用关系不按器官拆分（见 DECISIONS.md）
- [x] 包含 `snapshot_version` 与 `gaps[]`（显式声明的缺口）
- [x] 无 A 级边的分子不生成切片 → 前端走「无数据」路径

**验收**：切片总数 == `coverage` 视图中 `tier_a_edges > 0` 的行数。（已通过：2,862）

---

## T7 · 前端接入

- [x] 原型里写死的 `DB` 常量替换为切片 fetch
- [x] 手工坐标替换为自动布局（分层有向图：按 class 分泳道，按 compartment 分带）（目前只有药效学一类，泳道待 M2 接入其他通路时再做）
- [x] 保留原型已验证的：证据角标 A/B/C/D、器官筛选、水印切换、无数据状态、显式缺口区
- [x] 顶部显示 `snapshot_version` 与产品声明

### T7.1 · 本地预览与反馈闭环

开发期间不要靠双击 HTML 文件看效果 —— 页面全靠 JS 渲染且要 fetch 切片 JSON，
`file://` 协议下会被同源策略挡住。必须起本地服务器。

```bash
./dev.sh          # 默认 8000，端口被占用 ./dev.sh 8080
```

- M0 原型：`http://localhost:8000/prototype/index.html`
- M1 开发版：`http://localhost:8000/web/index.html`

在 Claude 桌面端里，可以直接让 Claude 跑 `./dev.sh`。如果聊天里出现一张带
`Open` 按钮的服务器卡片，点它就能在 Browser 面板里打开页面，并在同一个窗口里
边看边提意见；没有出现卡片就自己开浏览器访问上面的地址，效果一样。

**反馈循环的正确用法**：看到问题直接描述现象（"UGT1A1 的英文名溢出了六边形"），
不要替它想实现方案。视觉问题用截图比文字快。

### T7.2 · 每次改动后的自检

- [x] 切片 fetch 失败时页面不是白屏，而是显示明确错误
- [x] 证据角标 A/B/C/D 仍然可见且可筛选
- [x] 器官筛选后水印同步切换
- [x] 输入一个无记录分子，仍走「无数据」路径而非报错
- [x] 名称查不到时，与失败原因一并显示解析器返回的 `hint`（引导改用 CAS 号）；`needs_confirmation` 时先让用户确认

**验收**：对乙酰氨基酚的新版渲染结果与原型视觉一致或更好，且数据全部来自切片。

---

## T8 · 回归与覆盖率

- [x] 黄金集：`对乙酰氨基酚` `华法林` `他克莫司` `二甲双胍` `顺铂` `氯吡格雷` `秋水仙碱` + 1 个无记录化合物
- [x] 每个分子的输出快照存 `tests/golden/`，ETL 后自动 diff，变化需人工确认
- [x] 覆盖率报告：有多少分子能产出 A 级边、平均每条边几篇文献、多少蛋白无结构数据
- [x] ⚠️ 顺铂（无机配合物）与二甲双胍（高极性小分子）是解析层的压力测试；无记录化合物验证无数据路径

**验收**：8 个分子全部跑通且无异常，覆盖率报告可生成。

---

## M1 整体验收

1. 输入任意已批准小分子 → 要么产出 A 级靶点图，要么给出**明确分类的无数据原因**，不存在第三种结果
2. 每条展示的边都能点开看到来源库、记录 ID 与至少 1 条可验证证据（范围同 CLAUDE.md R3：PMID / DOI / 专利号 / 监管文件 / 来源库策展记录 ID）；没有文献的须标明「无文献引用」
3. 同一 snapshot 重跑 ETL，输出逐字节一致（幂等）（已验证：2026-12-16 在空库中完整重跑，11 张表内容与 2,862 份切片全部一致）
4. 代码中 grep 不到任何 KEGG 或 DrugBank 调用
5. 无结构数据、无通路记录、解析失败三种状态在 UI 上均可见且措辞不含推断性词汇

---

## 给 Claude Code 的开场 prompt

```
读 CLAUDE.md、ARCHITECTURE.md、DATA_SOURCES.md、M1_TASKS.md。

本仓库有五条不可违反的规则，见 CLAUDE.md §1。最重要的是 R1（禁止预测）
和 R2（无数据即显示无数据）——任何时候你发现某个字段查不到，
正确做法是显式标记无数据，不是找一个近似值填上。

从 M1_TASKS.md 的 T0 开始，一次做一个 task。
每个 task 完成后先跑它的验收标准，通过了再报告并等我确认下一个。
T2 是重点，不要为了进度牺牲它的完整性。

数据源白名单见 DATA_SOURCES.md §1-§6，白名单外的源一律先问我。
任何涉及数据源、ID 规范、证据分级或遍历规则的决策，写进 DECISIONS.md。
```

---

## 已踩过的坑（别重新踩）

| 坑 | 结论 |
|---|---|
| Reactome ContentService / PubChem PUG-REST | 对自动抓取 robots-disallowed，走官方下载 |
| UniProt REST 批量查询 | URL 有长度上限，accession 要分批 |
| anatomogram 器官路径 | 肾、脑、肺、心带祖先 transform，必须展平 |
| ChEMBL target | 可能是蛋白家族，必须展开到 UniProt 成员 |
| UGT1A1 / UGT1A6 / FAAH | UniProt 无 PDB 交叉引用，是无数据状态的天然测试用例 |
| CAS 号 | PubChem 的 CAS 来自 synonym 聚合，非权威，须二次确认 |
