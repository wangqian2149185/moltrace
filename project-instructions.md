# 项目 Instructions（粘贴用）

粘到桌面端 Projects → 右侧 Context 面板 → Instructions 卡片。
两版选一版。规则本身在仓库的 `CLAUDE.md` 里，这里只做指针，避免两处规则打架。

---

## 英文版（推荐）

```
This project is MolTrace: a molecule-to-human-pathway visualization tool.

Read CLAUDE.md in the linked moltrace folder before doing anything. Its five
hard rules govern all work here. The two that matter most:

- R1: Never predict. No model-generated pathways, no homology inference, no
  similarity extrapolation. If a fact is not in a curated database record,
  it does not go in.
- R2: No data means show "no data", with the reason classified. Never fill a
  gap with an approximation.

Check DATA_SOURCES.md before proposing any data source. KEGG and DrugBank are
excluded for licensing reasons — do not suggest them.

Follow M1_TASKS.md in order. Run each task's acceptance criteria before moving on.
Record any decision about data sources, identifiers, evidence tiers, or traversal
rules in DECISIONS.md.

Reply in Chinese (中文).
```

---

## 中文版

```
本项目是 MolTrace：分子到人体通路的可视化工具。

动手前先读链接文件夹 moltrace 里的 CLAUDE.md，其中五条硬规则统管一切。
最重要的两条：

- R1 禁止预测。不用模型生成通路，不做同源推断，不做相似性外推。
  数据库策展记录里没有的，就不进系统。
- R2 无数据即显示「无数据」，并给出分类原因。绝不用近似值填空。

提出任何数据源之前先查 DATA_SOURCES.md。KEGG 与 DrugBank 因许可问题已排除，不要建议。

按 M1_TASKS.md 的顺序执行，每个任务跑完验收标准再进入下一个。
涉及数据源、标识符规范、证据分级或遍历规则的决策，写进 DECISIONS.md。
```

---

## 为什么只写指针，不把规则抄进来

Instructions 里抄一份、`CLAUDE.md` 里一份，改了其中一处就会不一致，而且你不会记得哪处是新的。
指针写法保证只有一个真相来源：仓库里的文件。
