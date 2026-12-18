# MolTrace · 分子足迹

[English](README.md) | **简体中文**

分子在人体内的通路图谱 —— **只呈现已策展的证据**。

输入一个分子（名称 / CAS / SMILES / 数据库 ID），展示它在人体内的代谢通路、
药效学通路与毒理通路，定位到器官与亚细胞层级，每条作用关系都附带来源数据库与文献引用。

## 核心原则

**不做任何预测。** 查不到就显示「无数据」，不用模型、同源推断或相似性外推补全。
每条展示的作用关系至少携带 1 条可验证证据（PMID / DOI / 专利号 / 监管文件）。

完整约束见 [CLAUDE.md](CLAUDE.md)。

## 当前状态

早期开发（M3 阶段）。网页已读取真实快照：2,880 个分子的 ChEMBL 作用机制与 UniProt 蛋白信息，
PharmGKB 与 Reactome 策展的 3,058 步代谢与转运反应，以及 AOP-Wiki 的 93 条人类不良结局通路
（389 个事件、468 条关系）。来源库直接写明的关系为 A 级；另有 130 条由至多两步策展反应走出来的
B 级关系，画成虚线并附完整路径。已接入的来源里查不到记录的分子，页面会显示「无记录」并说明原因。

## 文档

| 文件 | 内容 |
|---|---|
| `CLAUDE.md` | 不可违反的规则、许可白名单、标识符规范、证据分级。**Claude Code 会自动读取** |
| `DATA_SOURCES.md` | 数据源清单、许可条款、接入方式与已知陷阱 |
| `ARCHITECTURE.md` | 架构、三层渲染、里程碑、开放问题 |
| `M1_TASKS.md` | M1 阶段 step-by-step 任务清单与验收标准 |
| `M2_TASKS.md` | M2 阶段任务清单：通路接入 |
| `M3_TASKS.md` | M3 阶段任务清单：毒理与级联 |
| `DECISIONS.md` | 决策日志。涉及数据源、ID 规范、证据分级的改动必须记录 |
| `docs/COVERAGE.md` | 当前快照的覆盖率报告 |
| `db/schema.sql` | 规范化图 schema |
| `prototype/` | M0 原型（单分子，对乙酰氨基酚），用于验证视觉范式 |

## 快速开始

```bash
# 环境（Python 3.11+，Postgres）
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# 建库
createdb moltrace && psql moltrace -v ON_ERROR_STOP=1 -f db/schema.sql

# 空流程自检（不下载数据）
.venv/bin/python etl/run_snapshot.py --dry-run

# 本地预览：http://localhost:8000/web/index.html
# 需要已灌入 Postgres 的快照，以及 data/slices/ 下的切片
./dev.sh
```

开发请从 `M1_TASKS.md` 的 T0 开始，按顺序执行，每步通过验收标准后再进入下一步。

离线版（打包若干分子，不需要数据库与本地服务，可直接分享）：

```bash
.venv/bin/python tools/build_static.py --snapshot-id <快照> --out /tmp/moltrace-static
```

## 数据来源与署名

解剖图 © EMBL-EBI Expression Atlas anatomogram (CC BY 4.0)
中文名 Wikidata (CC0) · 机制数据 ChEMBL (CC BY-SA 3.0) · 蛋白数据 UniProt (CC BY 4.0)
完整清单见 `DATA_SOURCES.md`。

## 声明

本工具仅展示公共数据库中已策展的记录，不做任何预测或推断。
内容不构成医疗建议，不得用于临床决策。
