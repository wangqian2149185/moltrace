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

## 2026-12-16 · T1 采用精简批量包，大包提取后删除
**理由**：原清单约需下载 14 GB。Mason 要求更快、更省且不损失准确性的办法，并选定此方案（约 3.2 GB）。
**决策**：
- ChEMBL 改用同版本 MySQL dump，只提取 `etl/fetch/sources.py` 中 `CHEMBL_TABLES` 列出的表；`compound_structures.molfile`（坐标块）不保留。
- InChIKey 取自 ChEMBL 自带的 `standard_inchi_key`，不下载 PubChem `CID-InChI-Key`（6.9 GB）。PubChem CID 走 UniChem 官方映射。
- PubChem 同义词只保留 UniChem 映射内的 CID，行内容原样。
- 提取只筛行、筛列，不改值、不做标识符映射。原始大包按官方校验和验证后删除，其 URL、大小、校验和与下载时间保留在各源的 `manifest.json`。
**代价**：
- 这是对 ARCHITECTURE.md §2.1"原样落盘"的例外，只适用于 ChEMBL 与 PubChem 两个大包。补取其他表需重新下载。
- ChEMBL 未收录的分子无法解析。对用户须说明"不在本快照收录范围"，不得说成"分子不存在"（R2）。
**影响**：`etl/fetch/`；T2 解析层的失败分类。

## 2026-12-16 · 快照不可变，上游版本钉死在代码里
**理由**：同一 snapshot 重跑必须得到一致结果。
**决策**：ChEMBL、UniProt、anatomogram 的版本写在 `etl/fetch/sources.py`，上游版本不符则报错。PubChem、UniChem、UBERON、GO 无法按版本请求，以首次下载的文件为准，记录上游日期或 `data-version`。已有 manifest 的源只复核 sha256，不重新下载；同一 snapshot id 的源版本与库内记录不一致则报错。
**影响**：`etl/fetch/`；`etl/run_snapshot.py`。

## 2026-12-16 · 新增 Wikidata，仅用于分子解析
**理由**：白名单内的源没有中文名；ChEMBL 未收录顺铂等金属配合物的结构，因而没有 InChIKey。Wikidata 为 CC0，Mason 已同意。
**决策**：
- 只取带 ChEMBL ID 的条目的中文名、CAS 号与 InChIKey。不作为任何作用关系的证据（它是社区编辑，不是策展库）。
- 名称与 CAS 按 ChEMBL ID 关联，且两边 InChIKey 必须一致。不按 InChIKey 关联，否则反铂的名称会落到顺铂上。
- 补 InChIKey 的条件：ChEMBL 标为小分子、非聚合物、Wikidata 中键唯一、不与任何其他分子冲突。来源记在 `compound.inchikey_source`。
- 凡以结构式或 InChIKey 命中这类分子，须让用户确认。
**影响**：CLAUDE.md §2；`etl/fetch/sources.py`；`etl/normalize/compounds.py`。新增源使源版本集合变化，按快照不可变原则启用新快照 `2026-12-chembl37-uniprot2026_04-r2`。

## 2026-12-16 · 盐型到母体只用 ChEMBL molecule_hierarchy，不用 InChIKey 骨架
**理由**：M1_TASKS T2.2 原写"前 14 位骨架匹配不同盐型"，实际不成立：氯吡格雷为 GKTWGGQPFAXNFI，其硫酸氢盐为 FDEODCTUSIWGLK。骨架相同的反而可能是不同的立体异构体。
**决策**：母体取策展记录；没有记录时 `parent_inchikey` 为 NULL，数据挂在分子自身。骨架相同的分子只作为候选列出，由用户选择。
**影响**：`compound.parent_inchikey`；`resolver/`。

## 2026-12-16 · 解析结果只有三种：唯一命中、候选列表、分类失败
**决策**：
- 失败原因在原定两类之外增加 `no_structure_identifier`（来源库有记录但没有 InChIKey，多为生物药）。这类条目按 §3 不入 `compound`，单列于 `unkeyed_molecule`，以免误报为"库中无此分子"。
- 一个名称命中多种形式时，仅当它们同属一个母体且母体本身也命中才取母体，否则列候选。
- ChEMBL 标明某名称没有单一结构、而有结构的命中只来自 PubChem 等聚合来源时，判为 `no_structure_identifier`。用 4,225 个已批准药物名核对时发现，否则庆大霉素、维生素 E 等 21 个名称会指到单一组分或其他形式。
- CAS 须校验位正确；至少两个独立来源一致才算确认，否则要求用户确认；命中多个分子时列候选。
- 名称查不到时提示用户改用 CAS 号（Mason 要求）。CAS 同样只查快照内的记录；仅单一来源支持时仍须用户确认。已输入 CAS、或来源库本就没有结构标识符时不提示。
- 检索键去空格与标点，但保留旋光标记 (+)/(-)/(±) 与数字间的分隔符，避免把不同物质压成同一个键。
**局限**：`硫酸氢氯吡格雷` 在现有数据源中没有记录，解析为"不在本快照收录范围"。不按"硫酸氢"等字样拆名推断。
**影响**：`resolver/`；`tests/test_resolver.py`。

## 2026-12-16 · 不新增 NMPA 目录，接受中文盐型名缺口
**理由**：现有白名单数据源没有中文盐型名。NMPA 目录可以补上，Mason 决定不加。
**决策**：`硫酸氢氯吡格雷` 这类名称返回"不在本快照收录范围"，并提示用户改用 CAS 号。
**影响**：`resolver/`；M1_TASKS T2.2。

## 2026-12-16 · ChEMBL 机制如何成为药效学边
**决策**：
- 一条边 = 母体分子 + 人类 reviewed 蛋白 + `action_type` 原词。盐型与母体的记录合并为一条边，每条来源记录各留一行 `edge_source`，注明原本属于哪个形式。
- 靶点为家族、复合物等时，按 `target_components` 展开。原始靶点的 ID、名称、类型与成员总数保留在 `edge_source`。**来源库策展的是"作用于该家族/复合物"，不是"分别作用于每个成员"**，因此 UI 必须归组显示，不得把成员当作各自独立的策展结论。
- `homologue` 不为 0 的成员是来源库用同源蛋白代替的，按 R1 不采用。
- 来源限定的突变型与策展备注原样保留（如对乙酰氨基酚对 TRPV1 的作用来自代谢物 AM404），UI 须显示。
**影响**：`etl/normalize/mechanisms.py`；`db/migrations/0003_mechanism.sql`；T7 须归组显示。

## 2026-12-16 · 哪些 ChEMBL 引用算证据
**决策**：
- 采用 PubMed、PMC、DOI、专利，以及监管文件 FDA、DailyMed（FDA 说明书）、EMA、HMA、PMDA。`evidence.kind` 因此增加 `pmcid`。
- 不采用 Wikipedia、KEGG（许可禁止）、ISBN、ClinicalTrials、Expert、BNF、IUPHAR 及 Other 等其余类型，因为它们不在 R3 列出的可验证证据之内。
- 没有可采用引用的边，以 ChEMBL 机制记录 ID 作证据（kind=`db_record`）。R3 允许这样做，但 UI 须按 R2 第 4 类注明"无文献引用"。
**影响**：`etl/normalize/mechanisms.py`；T7。

## 2026-12-16 · 画不成边的机制记录必须留下原因
**理由**：顺铂的靶点是 DNA，抗生素的靶点属于细菌。只说"无靶点记录"与事实不符（R2）。
**决策**：`mechanism_gap` 逐条记录原因：来源未指明靶点、无动作类型、靶点非人类、靶点非蛋白、靶点无组成蛋白、成员不在 UniProt 人类 reviewed 集合、成员为同源替代。没有 InChIKey 的分子不在此表，解析时已返回 `no_structure_identifier`。
**影响**：`mechanism_gap`；T6 的 `gaps[]` 与 T7 的无数据文案。

## 2026-12-16 · UniProt 依据同源蛋白的定位：保留，但单独标注
**理由**：CYP2E1 的内质网与线粒体定位，UniProt 标的依据是大鼠 P05182（ECO:0000250），不是人类实验。4,806 个人类蛋白带有这类注释。推断由 UniProt 策展人作出，本项目只转述，不自行推断。Mason 选定此方案。
**决策**：
- 每条定位按 UniProt 的证据代码标注依据：直接证据（0000269、0000303）、依据同源蛋白（0000250）、策展人推断（0000305）、序列模型预测（0000255）、未标明。
- `entity.cc_go` 只汇总直接证据的定位。其余依据只存在 `protein_location`，展示时必须连同依据一起显示，不标 A 级角标，不与直接证据混排。
- 仅由序列模型预测的定位（531 条）按 R1 不作为定位展示；若某蛋白只有这类记录，显示"无定位数据"并说明原因。
- 有多个证据代码时取最强的一个，顺序见 `etl/normalize/proteins.py` 的 `BASIS`；原始代码全部保留。出现未分类的代码即报错。
**影响**：`protein_location`；T6、T7。

## 2026-12-16 · 定位到 GO 用 UniProt 官方词表
**决策**：SL 编号到 GO-CC 的对照取自 UniProt `subcell.txt`，以提取后的小表随代码入库，表头记录版本与校验和；与快照的 UniProt 版本不符时 ETL 报错。词表没有给出 GO 的定位（如 Microsome）只保留原词，不自行匹配。条目中的 GO 交叉引用不使用，因为其中混有自动注释。
**影响**：`etl/reference/`；UniProt 升级时须重新生成。

## 2026-12-16 · 器官图由构建流程生成，坐标预先展平
**理由**：原 `web/assets/organs.json` 没有展平 transform，也没有包围盒；网页用的是自己内嵌的另一份数据。
**决策**：`precompute/organs.py` 从快照内的 anatomogram 生成 `web/assets/organs.json`，坐标已含全部 transform，包围盒按曲线实际范围计算。L1 与 L2 水印都读取这一份文件，因此网页须经 HTTP 打开，不能直接双击文件。`prototype/` 保持原样。
**影响**：`precompute/organs.py`；`web/index.html`。

## 2026-12-16 · 蛋白所在器官：人工小表，C 级
**理由**：UniProt 没有 CYP2E1 与两个 COX 的组织注释。Mason 选定由文献整理，并逐行确认后启用。
**决策**：内容在 `curation/protein_organs.tsv`，每行须有 PMID 与确认日期。存入独立的 `protein_organ` 表，数据库限定为 `manual_curation`、C 级。目前只有 CYP2E1（肝）、PTGS1 与 PTGS2（肾、胃）；其余蛋白显示"无器官数据"，不推断。
**影响**：`protein_organ`；T6、T7。

## 2026-12-16 · 一个蛋白在多个器官：同一条通路，不按器官拆分
**理由**：ChEMBL 机制记录没有说明作用发生在哪个器官。按器官拆成多条，等于增加来源没有下的结论（R1）。
**决策**：
- 药效学与药代动力学各自范围内，同一分子、同一蛋白、同一作用只有一条边和一个节点。器官是蛋白的属性，可以有多个，同时点亮。
- 点亮只表示该蛋白在此器官有表达，不表示药物已证实在此器官起效，UI 须写明。
- 药效学与药代动力学之间始终分开（`edge.class`）。
- 来源明确记录为某器官特有的通路（如日后的 PharmGKB、Reactome）须按来源分开。现有 `edge` 唯一约束不含 `class` 与 `organ_uberon`，接入这些源之前须先修改。
**影响**：T6 切片结构；T7 筛选；接入新通路源前的 schema 修改。

## 2026-12-16 · 分子切片的内容
**决策**：
- 结构沿用原型的 `DB`，坐标除外（由前端布局）。只为有 A 级边的分子生成；其余分子走"无数据"。
- 代谢、毒理、转运在 `gaps[]` 中标为 `source_not_integrated`（本快照未接入来源），不得显示为"没有记录"。
- 没有可采用文献的边，`refs` 只含 ChEMBL 记录号，并标 `has_literature: false`，UI 须注明"无文献引用"。
- 仅由序列模型预测的定位不写入切片，只给出条数 `locations_withheld`。
- ChEMBL 派生的边逐条标 `share_alike`，切片头部列出各来源许可。
**影响**：`precompute/slices.py`；T7。

## 2026-12-16 · 网页的查询方式与呈现规则
**决策**：
- 分子解析由本地服务 `web/server.py` 查本机 Postgres，只监听本机。作图内容只来自切片；运行时不访问任何外部数据库。
- 没有切片的分子显示 `mechanism_gap` 中的原因；查询服务或切片载入失败单独提示，不得显示为"无数据"。
- 家族或复合物靶点：只画一条线到整组，并注明来源记录没有对每个成员分别下结论。每组独占一行，避免连线穿过别的靶点而被看成靶点之间有作用。
- 分带取 UniProt 列出的第一条有直接证据的定位；没有直接证据的蛋白单独成带，其他依据的定位只在详情中标明依据后展示。
- 未接入的通路类别显示"尚未接入"，不作为可用的筛选项。
- 器官点亮只表示靶点蛋白在该器官有表达，页面须写明。
**影响**：`web/`、`dev.sh`。

## 2026-12-16 · 混合物的处理
**决策**（项目负责人同意）：
- 一条记录的结构式含多个不同的中性分子时（如复方新诺明），按 InChIKey 精确匹配列出组分，由用户点选。不判断主次，不把组分的数据并入复方。含离子或金属的记录是盐或配合物，不列组分；任一片段无法生成 InChIKey 时不列残缺清单。
- 名称或 CAS 命中来源库没有命名的记录时，先请用户确认。原因：聚合来源会把混合物的名称（如庆大霉素）挂在单一结构上。直接输入结构或记录编号时不提示。
- 没有单一结构的条目照实说明，并建议输入具体组分；来源标明为抗体、蛋白等类型的不提示。
**未做**：天然混合物的组分与比例。现有来源没有这些数据，需要时另行评估来源与许可。
**影响**：`resolver/resolve.py`、`web/app.js`。

## 2026-12-16 · 黄金集存档与比对
**决策**：8 个分子的解析结果与切片存于 `tests/golden/`，不含快照版本号。灌库流程结束时自动比对，有变化则以退出码 1 结束，人工确认后用 `--accept` 更新。CI 用真实样本重建并要求逐字一致。无记录化合物用 CHEMBL6329。
**影响**：`precompute/golden.py`、`etl/run_snapshot.py`、`docs/COVERAGE.md`。存档含 ChEMBL 派生数据（CC BY-SA 3.0），切片内已逐条标注。

## 2026-12-16 · M1 验收：证据范围以 R3 为准，重跑结果一致
**决策**（项目负责人同意）：M1 验收第 2 条原要求每条边至少 1 条 PMID，与 CLAUDE.md R3 不一致，改为按 R3。8,794 条 A 级边中 2,074 条没有 PMID，其中 1,543 条有其他文献或监管文件，531 条只有来源记录 ID，后者在界面标明"无文献引用"。
**验证**：用同一份原始数据在空库中完整重跑（约 15 分钟），11 张表的内容与全部切片一致。自增 ID 与 `built_at` 不参与比较，也不出现在输出中。

## 2026-12-16 · M2 范围与自动访问规则
**决策**（项目负责人同意范围）：M2 先做 PharmGKB 与 Reactome，暂缓 PathBank。步骤见 `M2_TASKS.md`。

**自动访问规则**：
- 可用 ETL 脚本下载：来源在白名单内、许可允许、文件是官方提供的批量下载、网站允许普通程序访问。脚本如实标明自己是程序，不冒充浏览器，并遵守访问间隔。下载前列出文件与大小，经批准后进行。
- 不用脚本：网站要求人机验证、拒绝程序访问，或条款禁止这种用途。改由人在浏览器里手动下载，或换来源。
- 网站只禁止 AI 爬虫时，脚本不得用来替 AI 抓取它的网页内容。
**影响**：`etl/fetch/`、`DATA_SOURCES.md`。

## 2026-12-17 · PharmGKB（ClinPGx）P1 摸底结论
**事实**（见 DATA_SOURCES.md §3）：
- 许可随下载包附 `LICENSE.txt`：CC BY-SA 4.0，另加"数据不得出售"一条，比单纯 CC BY-SA 更严。
- 文献挂在每一步上（3,263 行中 2,978 行带 PMID），满足 R3。
- TSV 无任何标识符；BioPAX 的蛋白无 UniProt，小分子仅 429/982 有 PubChem CID。
- 没有器官字段，只有细胞类型。
**待决**：是否再取 `genes` 与 `drugs`/`chemicals` 批量包做标识符映射（不取则这一源无法入库）；细胞类型到器官是否经本体映射。

## 2026-12-17 · 细胞类型到器官的映射规则
**背景**：PharmGKB 只给细胞类型，不给器官。项目负责人同意按 UBERON 本体映射。

**规则**（确定性，可复现）：
1. 细胞类型名在本体中按名称精确匹配（忽略大小写）到 `CL:` 条目；匹配不到则无器官。
2. 从该 CL 条目沿 `part_of` 与 `is_a` **只向上**走，遇到的第一个属于前端 11 个器官之一的 UBERON 条目即为器官。
3. **不得向下走**。例如「心肌细胞 part_of 初级循环器官」，由此推出心脏属于推断，违反 R1。
4. 本体文件用快照内的 `uberon.obo`，换快照须重算。

**实测**：47 种细胞类型中 10 种可映射，覆盖 3,902 行中的 1,835 行。其中 hepatocyte 映射到 UBERON:0002107 肝脏，占 1,708 行。其余按 R2 显示无器官数据。

**影响**：`etl/normalize/`、M2 的 P3 与 P4。本规则只用于定位，不作为作用关系的证据。

## 2026-12-17 · 对外发布方式：静态网站
**背景**：页面要能让其他用户打开链接就用，不必下载仓库、跑 ETL 和本机 Postgres。比较过三种做法：租服务器跑现有后端、静态网站、打包本地程序。

**决策**（项目负责人选定）：静态网站。作图本来就只读预计算切片；分子解析改为在 precompute 阶段生成分片的静态索引，由浏览器查询，不再需要 `/api/resolve`。整站放免费静态托管。步骤见 `RELEASE_TASKS.md`。

**约束**：
- 索引收录快照内全部分子，页面仍须区分「不在收录范围」与「已识别但无机制记录」（R2）。不得只收有切片的分子。
- 浏览器端解析与 `resolver/` 必须对黄金测试集逐项一致后才能上线；两边任一改动都要重跑这项对比。
- 发布的数据以 CC BY-SA 授权并在页面署名（ChEMBL ShareAlike）。接入 ClinPGx 后网站不得收费，该层单独成文件集并单独标注许可。
- 本地 `web/server.py` 保留，用于开发。

**影响**：`precompute/`、`web/`、新增发布流程。

## 2026-12-17 · 反应表与许可隔离的实现
**决策**（项目负责人同意按来源隔离）：
- 新增 `reaction` / `reaction_participant` / `reaction_evidence` / `reaction_gap`，均按 `source_db` 做列表分区，一个来源一张分区表。移除某一层执行 `DROP TABLE <分区>` 即可，不必逐行删，也不影响其他来源。白名单外的来源没有分区，插入直接被拒。
- 参与者角色限定为底物、产物、酶、转运体。每条反应至少要有底物或产物，A/B/C 级至少一条证据，由提交时触发的约束兜底，与 `edge` 同一套做法。
- 器官字段必须同时写明来源（`source` 或 `cell_type_ontology`），细胞类型原文一并保留。
- `edge` 的唯一约束由 (快照, 起点, 终点, 作用) 改为再加 `class`：同一对分子在药效与代谢下可以各有一条边，原约束会把它们挤成一条。
**影响**：`db/migrations/0006_reaction.sql`，已在 moltrace 与 moltrace_test 应用。

## 2026-12-17 · PharmGKB 通路的建模方式
**决策**：
- **一步反应**写进 `reaction`：底物、产物、酶、转运体各为参与者。**调控**（甲激活或抑制乙）不是「底物 → 产物」，写成 `edge` 的 ACTIVATOR / INHIBITOR，与 ChEMBL 的机制同表同形。
- 本快照只接入 Biochemical Reaction、Conversion、Transport、Activation、Inhibition 五种；Leads To（指向疾病）与 Complex Assembly 等记入缺口，留给 M3。
- **通路类别**取来源库自己的标注（文件名的 Pharmacokinetics / Pharmacodynamics）。两者都标时按反应类型分：转化与转运算代谢，调控算药效学。都没标则记为「未分类」，不猜。
- 标为 In_Progress 的草稿通路不入库，记入缺口。
- 参与者标识符走 PharmGKB 自己的词表（名称在同一来源内精确匹配到 PA 编号，同名多义的不选），再由 PA 编号取 UniProt 与 InChI。跨库不做模糊匹配。
- 酶或转运体映射不到时只丢掉它自己并记下原因，这一步仍然入库；底物或产物映射不到才整步丢弃。
- 反应的 `source_record_id` 用行内容的摘要：来源库的行没有 ID，这样重跑结果一致且与行序无关。
**影响**：`etl/fetch/sources.py`、`etl/normalize/pathways.py`、`etl/normalize/organs.py`。
**结果**：3,263 行中入库 542 步反应与 115 条调控边，另有 3,345 条缺口，每条都带原因。对乙酰氨基酚的葡萄糖醛酸化、硫酸化、生成 NAPQI 与谷胱甘肽结合均为 A 级，定位在肝脏。

## 2026-12-17 · 切片结构升级到第 2 版
**决策**：切片新增 `reactions`（含参与者、器官及其依据、文献、许可）与 `no_record`；反应里的代谢物也有节点，带 InChIKey。`gaps` 中的「尚未接入」只剩毒理。有 A 级作用关系**或**在某一步反应里当底物或产物的分子才生成切片，共 3,043 份。
**界面**：「尚未接入」与「无记录」措辞分开；代谢泳道按「底物 → 产物」分层，酶标在箭头上，转运画成节点上的回环；只在反应里出现的酶不进药效学泳道。
**影响**：`precompute/slices.py`、`precompute/golden.py`、`web/app.js`。

## 2026-12-17 · Reactome 的接入方式
**许可**：核实许可页，数据为 CC0，可商用，署名非强制但照样标注。

**决策**：
- 用 BioPAX Level 3 全量包，只解压 `Homo_sapiens.owl`，原包随即删除；MySQL dump 需要另装数据库，不用。
- **交叉引用只认 UniProt、ChEBI、GENE ONTOLOGY、Reactome、Pubmed 五种。Reactome 的 BioPAX 里混有 KEGG 的 COMPOUND 编号（481 处），按 R5 一律丢弃，既不入库也不用作映射。** 这条写成了测试。
- 小分子经 ChEBI → UniChem `src1src7` → ChEMBL → 本快照的 InChIKey。为此 unichem 源新增一个映射文件，快照号随之改变。
- 酶常被记成复合物或蛋白集合（EntitySet）。按与 ChEMBL 蛋白家族相同的规则展开到蛋白成员，并保留整体的名字，便于说明来源记的是整组。
- 反应的**通路类别取 Reactome 自己的顶层通路**：Metabolism → 代谢，Transport of small molecules → 转运，其余一律记为「未分类」，不替来源判断。
- **亚细胞区室只在一步反应的所有参与者都在同一区室时才记**，否则留空，不挑一个。
- 只收至少有一个小分子参与者的反应（2,516 个）。其余 6,045 个是纯蛋白反应，没有可查询的分子，永远不会出现在切片里，计入统计但不逐条写缺口。
- **计算推断**：BioPAX 没有可筛选的标记字段。部分反应的策展备注写着依据其他物种的实验，这段原文照录在反应说明里，由用户自行判断。这与 UniProt 的「同源注释单独标明」做法一致，但粒度更粗，待来源库提供字段后再细分。
**影响**：`etl/fetch/sources.py`、`etl/normalize/reactome.py`、`db` 的 reactome 分区。
**结果**：16,179 个人类反应中入库 2,516 个，1,811 个带区室，平均每步 3.23 篇 PMID。对乙酰氨基酚 → NAPQI（R-HSA-76397，内质网腔）与 PharmGKB 的同一步互为佐证，两个来源并列显示。

## 2026-12-17 · 代谢泳道改画成「底物 → 反应 → 产物」
**决策**：一步反应单独画一个小节点，底物连进来、产物连出去。原先对每个底物与每个产物两两连线，会被看成「每个底物各自变成每个产物」，而来源库并没有这么说。反应节点上标反应类型、证据等级与酶。
**影响**：`web/app.js`。

## 2026-12-17 · 跨源：不合并，只陈述
**背景**：PharmGKB 与 Reactome 都记录了「对乙酰氨基酚 → NAPQI」，但参与者写法不同（Reactome 还列了氧气与水）。严格按全部参与者比对，全库只有 4 对能算同一步。

**决策**：
- **不合并记录。** 合并会把 ShareAlike 且不得出售的 PharmGKB 数据与 CC0 的 Reactome 数据混成一条，许可无法再分层剥离；数据库里两者本来就在各自的分区。
- 在切片里按**查询分子自身的转化**比对：同为底物、且产物有交集，就在两条记录上各加一条 `agrees_with`，界面显示「2 个来源」。这只是陈述两个来源各自写了什么，不声称两条记录等同，也不忽略任何参与者。
- 甲记 X → Y、乙记 Y → X 时标 `opposite_direction`。**措辞是「方向相反」，不是「冲突」**：雌酮与雌二醇这类互变反应，两个来源各记一个方向都对。界面明说可能是可逆反应，也可能是来源不一致，由看的人判断。
- 不引入「忽略辅因子后再比对」的名单：哪些算辅因子是判断，葡萄糖、胆固醇、甘氨酸都在高频表里，一旦列名单就可能把真实差别藏掉。

**实测**：187 条 Reactome 记录与 19 条 PharmGKB 记录互为佐证；37 条方向相反。
**影响**：`precompute/slices.py`、`web/app.js`。

## 2026-12-17 · 切片的排序键必须唯一
**问题**：完整重跑比对时发现两份切片字节不同。不是数据有差别，而是边的排序键（分子、蛋白、作用）不唯一——同一对分子在药效学与代谢下可以各有一条 INHIBITOR 边，数据库返回的先后就不固定了。
**决策**：边的排序键加上通路类别，反应的排序键加上来源库。凡是进切片的查询，排序键都必须能唯一确定顺序。
**验证**：改后在两个库各生成一次，3,293 份切片逐字节相同。
**影响**：`precompute/slices.py`，并补了测试守住顺序。

## 2026-12-17 · 通路层级怎么用
**决策**：
- 每步反应存一条**来源库自己的通路归属链**（`reaction.pathway_path`，顶层在前）。有多条上级时按 ID 取第一条，顺序固定可复现；不归并、不改写来源库的分类。PharmGKB 没有层级，该列为空。
- 顶层通路列表写成 `web/assets/pathways.json`，**只列本快照确实有反应的通路**。若把来源库的全部通路都列出来，灰色会被当成「查过没有」，而实际上是我们没收录（本快照只收有小分子参与的反应）。界面上写明了这一点。
- 界面：顶层通路排成一行，当前分子出现过的点亮，其余灰显；反应详情里显示完整归属链，并链到来源库的通路页。
**暂未做**：可缩放的全局通路图。它需要整套布局与层级折叠，属于独立的工作量，数据这边已经齐了（层级链已入库），要做随时可以接。
**影响**：`db/migrations/0007_pathway_path.sql`、`etl/normalize/reactome.py`、`precompute/pathways.py`、`web/`。

## 2026-12-17 · M3 范围与 AOP-Wiki 的三条硬性约束
**决策**：M3 做 AOP-Wiki 导入与 B 级确定性遍历，CTD、ToxCast 暂缓。步骤见 `M3_TASKS.md`。

**AOP-Wiki 的三条约束**（依据见 `DATA_SOURCES.md` §4，2026-12-17 核实）：
1. **许可逐条判断**：许可挂在每一条 AOP 上（`All rights reserved` / `BY-SA` / `Open for adoption`），不是整库一个许可。只导入后两种，ARR 一律不导入并记录条数。BY-SA 有 ShareAlike 传染性，与 PharmGKB、ChEMBL 同层隔离。
2. **物种必须显式过滤**：`taxonomy` 是自由文本，AOP 大量是在鼠、鱼上策展的。只收明确适用于人类的，其余记入缺口表写明「非人类来源」，不展示。跨物种外推属于 R1 禁止的预测。
3. **分子只按 InChIKey 对接**：stressor 名下会混入不相关化学物（样本中名为 Acetaminophen 的 stressor 同时列了 Acetamide 与 Acetohexamide）。只在 `chemical` 节点自带的 InChIKey 精确命中时建立「分子 → MIE」这条入口边，不按 stressor 名字匹配。

**另记**：KER 自带的 `weight-of-evidence`（High/Moderate/Low）是来源库自己的定性评级，原值展示，不折算成我们的 A/B/C/D，两套含义不同。
**影响**：`M3_TASKS.md`、`DATA_SOURCES.md`、后续 `etl/fetch/sources.py` 与 `etl/normalize/`。

## 2026-12-17 · 毒理级联单独建表，不挤进 edge
**决策**：毒理级联用 `tox_event` / `tox_relation` / `tox_aop` 一组新表（迁移 `0008_tox_cascade.sql`），不复用 `edge` 与 `reaction`。
**理由**：
- `edge` 是「分子 → 蛋白」，`reaction` 是「底物 → 产物，某酶催化」。级联的节点是**事件**，没有 InChIKey 也没有 UniProt 号，塞进 `entity` 就得给它编一个假主键。
- 事件自带生物组织层级（分子/细胞/组织/器官/个体/群体），这是 `edge` 没有也不该有的维度。
- 仍按 `source_db` 分区，与 0006 一致，整层剥离的能力不变。
**两处跟着来源库走的安排**：
- `adjacency`（adjacent / non-adjacent，实测 2,996 / 344）与证据强度（High 1,307 / Not Specified 1,135 / Moderate 749 / Low 149）挂在**AOP 与 KER 的归属关系**上，不在 KER 自身，所以放在 `tox_aop_relation`。同一条 KER 在不同 AOP 里可以有不同的评级，这是来源库的设计，不合并。
- KER 自身的 `weight-of-evidence` 2,088/2,381 是空的，有值的也是自由 HTML 正文（「Overall weight of evidence: Moderate」之类），不是可取值字段。原样存进 `note`，不解析、不折算成 A/B/C/D。
**证据呈现**（项目负责人 2026-12-17 同意）：AOP-Wiki 八成条目抽不出 PMID/DOI，按 R3 以「数据库策展记录 ID」入库并直链原页，能抽到文献的额外附上；界面上「文献支持」与「策展记录」分开显示，不让人以为每条级联背后都有论文。
**影响**：`db/migrations/0008_tox_cascade.sql`、`db/schema.sql`、`tests/test_schema_guards.py`。

## 2026-12-17 · AOP-Wiki 的四条取舍
**决策**（M3 · P3/P4，代码在 `etl/normalize/aopwiki.py`）：

1. **成员以 KER 两端为准**。来源库每条 AOP 自己的 `key-events` 列表并不完整：599 条里有 108 条的 KER 指向了没列进成员的事件，共 172 处。AOP 260 漏掉的正是它标题里写着的「蛋白加合物形成」。KER 是这条 AOP 自己列出来的，它的上下游就是这条级联的事件，按成员收进来。这是读来源，不是推断。
2. **物种只认本体编号**。NCBI 9606 与来源库受控毒理物种表的 WCS_9606 算数；只有维基用户自由文本写着「human, mouse, rat」之类的不算，单独记 `species_free_text_only`（15 条）。跨物种外推是 R1 禁止的预测。
3. **器官存两列**。`organ_uberon` 是来源库原样给的编号，`display_organ` 是沿 UBERON/CL 本体向上得到的解剖图器官。来源库给的粒度常比解剖图细（前额皮质、血浆、呼吸道），347 个带器官的事件里只有 122 个本身就是解剖图上的器官。两列分开，免得把上溯结果写回去冒充来源库给的值。
4. **事件涉及的蛋白只收能直接对接的**。`biological-object` 的 497 条里 176 条来自 PRO，其中只有 23 条形如 `PR:<UniProt 登录号>` 可直接对接，另外 153 条是 PRO 内部编号，要靠 PRO 本体才能映射，而本快照没有收这个源。对不上的记 `object_not_in_snapshot`，不按名称猜。

**入库口径**：许可允许 + 有人类本体编号 + 至少一个应激源的化学物在本快照里，三条全中才入库。599 条里入库 93 条、丢弃 506 条，每条丢弃只记一个决定性原因，代码里以断言写死「入库 + 丢弃 = 来源总数」。
**影响**：`etl/normalize/aopwiki.py`、`etl/normalize/organs.py`（新增 `organ_above`）、`db/migrations/0009_tox_display_organ.sql`、`etl/run_snapshot.py`、`tests/test_aopwiki.py`。
