# DATA_SOURCES.md — MolTrace 数据源清单与接入方式

核实时间：2026-12-16。许可条款会变，每次大版本前重新核实一遍。

---

## 1. 分子解析层（name / CAS / SMILES → 标识符）

| 源 | 端点 | 说明 |
|---|---|---|
| PubChem PUG-REST | `pubchem.ncbi.nlm.nih.gov/rest/pug/` | name/SMILES/InChIKey → CID。**对自动抓取 robots-disallowed**，批量走 FTP：`ftp.ncbi.nlm.nih.gov/pubchem/` |
| UniChem | `ebi.ac.uk/unichem/` | 跨库 ID 映射的权威入口，优先于自写匹配。批量映射文件在 `ftp.ebi.ac.uk/pub/databases/chembl/UniChem/data/wholeSourceMapping/` |
| ChEBI | EBI | 小分子本体，代谢物首选 |
| ChEMBL | `ebi.ac.uk/chembl/api/data/` | molecule 端点，药物名与 synonym |
| Wikidata | `query.wikidata.org/sparql` | CC0。中文名、CAS、ChEMBL 缺失的 InChIKey。**社区编辑，仅用于解析，不作证据** |
| RxNorm | NLM | 临床药名、复方制剂拆解 |

**坑（Wikidata）**：查询超时也返回 HTTP 200，正文截断后附异常栈，CSV 会静默丢行，必须用 JSON 并分批。按 User-Agent 拒绝匿名客户端。

**坑（InChIKey）**：标准 InChI 不编码金属配位几何，顺铂与反铂的 InChIKey 完全相同，名称不能按 InChIKey 关联。

**坑**：CAS 号在 PubChem 中来自 synonym 聚合，非权威；一个 CAS 可能命中多个 CID（盐型、水合物）。必须做盐型/母体归一（parent compound）后再查靶点。

---

## 2. 药物作用机制层（药效学）

### ChEMBL — 主力，A 级
- 端点：`https://www.ebi.ac.uk/chembl/api/data/mechanism?molecule_chembl_id={id}&format=json`
- 字段：`mechanism_of_action`、`action_type`、`target_chembl_id`、`mechanism_refs[]`
- `action_type` 是受控词表（agonist / inhibitor / opener / degrader / blocker …），直接作为边的类型，不要自己造词
- 许可：CC BY-SA 3.0（ShareAlike，见 CLAUDE.md §2）
- 批量：下载 dump，不要靠 REST 遍历。实际使用 MySQL dump（2.1 GB，纯文本 SQL，可按表提取）

**实测样例**（对乙酰氨基酚 CHEMBL112，3 条记录）：
- Cyclooxygenase inhibitor / INHIBITOR / CHEMBL2094253 → 5 条 PMID
- Anandamide amidohydrolase inhibitor / INHIBITOR / CHEMBL2243 → 1 条 PMID
- Vanilloid receptor opener / OPENER / CHEMBL4794 → 2 条 PMID

注意：ChEMBL 的靶点可能是**蛋白家族或复合物**（如 CHEMBL2094253 = Cyclooxygenase，涵盖 PTGS1+PTGS2），渲染时必须展开到具体 UniProt 成员，不要把家族当单个蛋白画。

### Open Targets — 交叉验证
- GraphQL：`https://api.platform.opentargets.org/api/v4/graphql`，无需鉴权
- 批量：FTP / BigQuery / AWS Open Data
- 许可：开放，学术与商业均可，需引用
- 用途：`mechanismsOfAction`、靶点-疾病、药理警戒；与 ChEMBL 不一致时标记冲突，不要自动择一

### Guide to PHARMACOLOGY (IUPHAR/BPS)
- 受体与配体的权威定量数据，补充 ChEMBL 覆盖不到的受体药理

---

## 3. 药代/代谢通路层

### PharmGKB — PK/PD 策展通路，A 级
**网站已更名为 ClinPGx**（`clinpgx.org`），数据仍称 PharmGKB，标识符仍是 `PA*`。核实于 2026-12-17。

- 批量包：`https://api.clinpgx.org/v1/download/file/data/{name}.zip`，303 跳转到 `s3.pgkb.org`
  - `pathways-tsv` 203 KB，286 条通路，每条一个 TSV
  - `pathways-biopax` 586 KB，129 条通路的 BioPAX（覆盖不到一半）
  - 两者均为 2026-12-05 构建。旧域名 `api.pharmgkb.org` 已不解析，`www.pharmgkb.org` 跳转到 ClinPGx
- 许可：CC BY-SA 4.0，随下载包附 `LICENSE.txt`（已存档）。除署名与 ShareAlike 外另有一条：
  **"Under no circumstances can ClinPGx data be sold for other's private or commercial use."**
  → 比单纯的 CC BY-SA 更严，商业计划须把这一层整体剥离（见 CLAUDE.md §2 ShareAlike 传染性）
- 署名指向 `clinpgx.org/page/citingClinpgx`
- 机器人规则：`Content-Signal: ai-train=no`，并点名禁止多个 AI 爬虫。按 DECISIONS.md 2026-12-16 的规则，
  下载官方批量包可用脚本（如实标明自己是程序），但不得用脚本代抓网页内容

**TSV 字段**（11 列）：`From` `To` `Reaction Type` `Controller` `Control Type` `Cell Type` `PMIDs` `Genes` `Drugs` `Diseases` `Summary`
- 3,263 行，2,978 行带 PMID，共 5,834 条引用 → **文献挂在每一步上**，可满足 R3
- 反应类型：Biochemical Reaction 1,880、Transport 402、Inhibition 384、Leads To 286、Activation 220，其余少量
- ⚠️ **TSV 只有名称，没有任何标识符**。`From`/`To` 是化合物名或基因符号，`Controller` 是基因符号
- 71 个文件名带 `In_Progress`（草稿通路），须单独标注或排除

**BioPAX 字段**：带 GO 亚细胞定位与 PublicationXref，但标识符仍不全
- 小分子 982 个：429 个有 PubChem CID，173 个只有 PharmGKB ID，347 个无任何 xref
- 蛋白 2,018 个：只有基因符号与 PharmGKB 基因 ID，**没有 UniProt**
- → 要落到 InChIKey 与 UniProt，必须另取 ClinPGx 的 `genes` 与 `drugs`/`chemicals` 批量包做映射

**器官**：没有器官字段，只有 `Cell Type`（47 种，hepatocyte 1,708 行最多，633 行为 `null`）。
细胞类型经本体映射到器官，规则见 DECISIONS.md 2026-12-17。已有的 `uberon.obo` 内含 1,484 个 CL 条目，不需要新增数据源。

**标识符映射包**（同一许可，2026-12-05 构建）：
- `genes` 2.9 MB，25,041 个基因，18,082 个带 UniProtKB 交叉引用，25,032 个带 HGNC ID
- `drugs` 0.7 MB，3,773 条，1,924 条带 InChI；`chemicals` 0.8 MB，5,339 条，2,837 条带 InChI
- 实测：BioPAX 中 311 个蛋白有 298 个可得 UniProt，115 个小分子有 94 个可得 InChIKey

### PathBank — 器官/细胞器注释最全
- `pathbank.org`，Open Database License
- 下载：SVG/PNG 图像 + BioPAX / SBGN / SBML / PWML；化合物与蛋白复合物信息
- 关键优势：每条通路带**器官、细胞器、亚细胞区室、辅因子、分子定位**注释 —— 这是"肝脏背景图"需求的直接数据来源
- 2.0 版强化了药物代谢与药物作用机制通路
- 注意：>95% 的通路不在其他库中，覆盖面大但需要与 Reactome 做去重

### Reactome — 通路骨架，A 级
核实于 2026-12-17：许可页写明**数据与派生文件为 CC0**，图示为 CC BY 4.0，代码 Apache 2.0。

- 接入：`https://reactome.org/download/current/biopax.zip`（BioPAX Level 3，165 MB，含 15 个物种）。
  只解压其中的 `Homo_sapiens.owl`（压缩后 25 MB），原包随即删除，校验和留在 manifest 里。
  另取三个小表：`ReactomePathways.txt`、`ReactomePathwaysRelation.txt`、`ReactionPMIDS.txt`
- 版本号取自 `ContentService/data/database/version`（只返回一个数字，不是抓网页）。本次为 **98**
- 人类部分实测：16,179 个反应、2,889 条通路、183,131 条交叉引用
- ⚠️ **BioPAX 里混有 KEGG 的 COMPOUND 编号**（481 处）。按 R5 一律丢弃，不入库也不用作映射；
  代码里只认 UniProt、ChEBI、GENE ONTOLOGY、Reactome、Pubmed 五种
- ⚠️ BioPAX **没有**"计算推断"的标记字段，无法据此筛选；部分反应的策展备注写着依据其他物种的实验，
  这段原文照录在反应的说明里
- 小分子只有 ChEBI 编号，需经 UniChem `src1src7`（ChEMBL ↔ ChEBI，372 KB）再落到本库的 InChIKey
- 酶常记成复合物或"蛋白集合"（EntitySet），按与 ChEMBL 蛋白家族相同的规则展开到成员
- ContentService 的数据端点对自动抓取 robots-disallowed，ETL 只走上面的下载地址
- 关键字段：`compartment`（亚细胞区室）、`literatureReference`（文献）—— 直接满足两项核心需求
- 层级：TopLevelPathway → Pathway → Reaction → PhysicalEntity，天然适合做"全局灰底 + 局部高亮"的分层缩放
- 许可：注释 CC0，代码 CC BY 4.0
- ⚠️ **不要碰 Functional Interaction (FI) Network**（含授权 KEGG 注释，不可再分发）

### WikiPathways
- CC0，GPML 格式，社区策展，用于补 Reactome/PathBank 的空缺

---

## 4. 毒理层

### AOP-Wiki — 毒理级联的理想结构
- 结构：Stressor → MIE（分子起始事件）→ KE（关键事件，带生物组织层级）→ KER（关键事件关系）→ AO（不良结局）
- 这正好对应"级联反应"需求，而且**层级标注**（Molecular / Cellular / Tissue / Organ / Individual / Population）可直接映射到 UBERON 与 GO-CC
- 下载：全量 XML（季度存档 `aopwiki.org/downloads/aop-wiki-xml-YYYY-MM-DD.gz` + 每晚导出 `aop-wiki-xml.gz`）；另有 RDF/SPARQL 端点
- 注意：未关联到 AOP 的孤立 KE/KER 不在 XML 导出中

**许可（2026-12-17 核实）**：许可是**逐条 AOP** 的，不是整库一个许可。
- 取值三种：`All rights reserved`（保留所有权利）/ `BY-SA` / `Open for adoption`
- 写在 XML 的 `aop/status/wiki-license`，可在导入时逐条判断
- 站点说明：Open for adoption 的 AOP 按 BY-SA 授权，允许商业使用；ARR 的 AOP 在到期并经 30 天宽限后自动转为 BY-SA（2.8 版起）
- 对我们的约束：**只导入 BY-SA 与 Open for adoption，ARR 一律不导入**。BY-SA 有 ShareAlike 传染性，与 PharmGKB、ChEMBL 同层处理
- robots.txt 的规则全部是注释，站点未禁止程序访问

**结构实测（2026-12-17，以 AOP 26 的单条 XML 为样本）**：
- 化学物节点自带 `jchem-inchi-key` / `indigo-inchi-key`、CASRN、DSSTox ID → 可直接按 InChIKey 对接我们的主键
- 分子接入路径：`stressor/chemicals/chemical-initiator` → `chemical`。但 stressor 名下可能混入不相关化学物（样本中名为 Acetaminophen 的 stressor 同时列了 Acetamide 与 Acetohexamide），**只能按 InChIKey 精确匹配，不能按 stressor 名字**
- KE 带 `biological-organization-level`、`cell-term`（CL）、`organ-term`（UBERON），后两者填充稀疏（样本 14 个 KE 中 6 个有 cell-term、0 个有 organ-term）
- KER 带 `adjacency` 与 `weight-of-evidence`（High/Moderate/Low），是来源自己的定性评级，不要折算成我们的 A/B/C/D
- `taxonomy` 是自由文本（样本中 `name=rodents`，`source=ApacheUser`），**物种适用性必须显式过滤，否则会把鼠、鱼上的级联当成人体通路**
- `references` 是自由 HTML 文本，不是结构化 PMID 字段，PMID/DOI 需要从文本里抽，抽取率待 P1 实测
- `vendor-specific` 段把内部 UUID 映射到公开的 AOP-Wiki 数字编号（AOP / KE / KER / stressor 各一套）

**全量实测（2026-12-17，季度存档 `aop-wiki-xml-2026-10-01.gz`，10.1 MB，sha256 `317c591d…`）**：

| 项 | 数 |
|---|---|
| AOP | 599（BY-SA 528 / Open for adoption 41 / **All rights reserved 30**） |
| 关键事件 KE | 1,602（Cellular 542、Molecular 449、Tissue 222、Organ 196、Individual 157、Population 36） |
| 关键事件关系 KER | 2,381 |
| 应激源 stressor | 757（442 个挂了化学物；6 个挂了不止一个） |
| 化学物 | 440（416 个自带 InChIKey） |
| 物种术语 | 357（221 个来自 NCBI；其余是自由文本或维基用户自建） |

- **定位**：348 个 KE 有 `organ-term`（347 个是 UBERON），428 个有 `cell-term`（426 个是 CL）。即约两成 KE 能直接落到器官或细胞类型上，其余只有生物组织层级
- **AOP 与应激源的归属**：`aop/aop-stressors/aop-stressor@stressor-id`，260 个 AOP 有，共 870 条
- **物种**：严格判定（`source-id` 为 `9606` 或 `WCS_9606`）只有 3 个术语；许可合格的 569 个 AOP 中，376 个在 AOP 或其 KE 上声明了人类，其中 195 个同时有应激源，覆盖 220 个 InChIKey
- **与现库交集**：这 220 个里 164 个在当前快照的 `compound` 表中有完全相同的 InChIKey（按骨架前 14 位匹配则为 198）
- **文献是最大的缺口**：`references` 是自由 HTML。把 KE/KER 整个节点的文本都扫一遍，也只有 325/1,602 个 KE 与 394/2,381 个 KER 能抽出 PMID 或 DOI（PMID 远少于 DOI：KE 80 个、KER 93 个）。其余条目能拿出来的只有 AOP-Wiki 自己的策展记录编号
- 对乙酰氨基酚命中 1 条 AOP：「CYP2E1 activation and formation of protein adducts leading to neurodegeneration」，BY-SA，声明人类，4 个 KE、8 条 KER

### 补充
- **CTD**（Comparative Toxicogenomics Database）：化学物-基因-疾病关系，带 PMID
- **EPA CompTox / ToxCast**：高通量筛选数据，可作为"硬性指标"证据类型
- **T3DB**：毒素与毒性靶点

---

## 5. 蛋白与结构层

### UniProt — 可用，REST 稳定
- `https://rest.uniprot.org/uniprotkb/{accession}.json?fields=...`
- 批量查询：`/uniprotkb/search?query=accession:(P1 OR P2)&fields=...`（注意 URL 长度上限，分批）
- 关键字段：`cc_subcellular_location`（亚细胞定位，含翻译后转运等细节）、`xref_pdb`（PDB 交叉引用）
- 定位词表：`docs/subcell.txt`，给出 SL 编号到 GO-CC 的官方对照；已提取为 `etl/reference/uniprot_subcell.tsv`，须与快照的 UniProt 版本一致
- 许可：CC BY 4.0

**实测注意**：人源 UGT1A1、UGT1A6、FAAH 在 UniProt 中**没有 PDB 交叉引用**。
这类情况必须显示「无结构数据」，不得用同源模型或非人源结构顶替（R1）。

### RCSB PDB
- 结构详情与图片链接：`https://www.rcsb.org/structure/{pdb_id}`
- 原型中只存 PDB ID + 链接，不下载结构文件

---

## 6. 解剖与本体层

### EBI anatomogram — 人体器官 SVG
- npm：`@ebi-gene-expression-group/anatomogram`（代码 Apache-2.0；SVG 资源随 Expression Atlas 以 **CC BY 4.0** 发布，必须署名）
- 人类文件：`homo_sapiens.male.svg` / `.female.svg` / `.brain.svg`
- 每个器官路径的 `id` 就是 **UBERON ID**（如 `UBERON_0002107` = 肝脏）→ 与通路的器官注释直接对齐，无需手工映射
- ⚠️ **坑**：部分器官（肾、脑、肺、心）的路径带祖先 `transform`（matrix/translate）。直接取 `d` 会错位，必须把变换链展平或连同 transform 一起渲染
- 原型中已抽取 12 个器官，含展平后的包围盒，总计约 49KB

### 本体
- UBERON（器官/组织）、GO Cellular Component（亚细胞）、EFO（疾病/表型）

---

## 7. 文献层

- **Europe PMC REST**：`https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=...`，用于把 PMID 渲染成"作者/期刊/年份/标题"
- 严格限制：**只渲染数据库自带的 PMID，不做自由检索补全**。否则等于用检索结果替数据库下结论，违反 R1

---

## 8. 明确排除

| 源 | 原因 |
|---|---|
| KEGG | API/下载的商业与再分发受授权限制 |
| DrugBank | CC BY-NC 4.0 非商用；2026 年起学术版下载暂停（官方称正在更新分发方式） |
| Reactome FI Network | 含授权 KEGG 注释，不可再分发 |

---

## 9. ETL 节奏建议

| 源 | 更新频率 | 拉取方式 |
|---|---|---|
| ChEMBL | 季度 | 完整 dump |
| Reactome | 季度 | 下载页全量 |
| PathBank | 不定期 | 全量包 |
| PharmGKB | 月 | Downloads 批量 |
| UniProt | 每 8 周 | 人类 reviewed 子集 |
| AOP-Wiki | 季度 | XML 存档 |
| Open Targets | 季度 | FTP release |

每次全量重建生成新的 `snapshot_version`，旧版本保留至少两代以便回滚与对比。
