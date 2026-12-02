---
slug: self-improving-compound
name: self-improving-compound
displayName: 自改进底座
description: 经验层自改进底座（FTS5 教训库）。提供 learnings.py 写入/检索/统计接口，供 reflection-compound 复盘流程落地「可复用教训」；同时承担 Skills / Agents 资产的周度体检与装配建议。触发词：迭代装配、装配检查、周度资产体检、教训库检索。
version: 1.0.0
tags:
  - 工具
  - 自改进
  - 知识管理
agent_created: true
---

# self-improving-compound（SI-Compound）· 周度迭代装配

> 版本 v1.0.0 · 2026-09-14 由桩件（STUB）重建为可执行 SKILL
> 权威配置：`scripts/setup-cron.json`（周度 cron 读取此文件确定检查范围与门控阈值）

## 功能描述

对工作区内的 **Skills / Agents 资产做周度体检与装配**：核对每个资产的 SKILL.md 是否存在、是否落后、是否仅为占位桩件，按 quality gate 给出三档判定，产出可执行建议清单。

本 Skill 是"资产层"的自我改进闭环；"经验层"的自我改进由 `reflection-compound`（位于 `skills/reflection-compound/`）承担，两者互补、不重叠。

> **层级关系（2026-10-24 统一规范 v1 起）**：各自建 skill 内嵌的 `references/learnings.md` 为经验**明细源**（L1/L2/L3 分级、固化执行在 skill 内完成）；本库（lessons_v2）只存跨 skill 通用的**抽取条目**，`area="skill:<slug>"` 前缀可回溯至对应 skill 的明细库。

## 触发词

- 定时：每周五 12:15（cron `6f934308`，isolated session）
- 手动：「迭代装配」「装配检查」「周度资产体检」

## 执行流程（5 步）

1. **读取配置**：`scripts/setup-cron.json` → 得到检查根目录、忽略清单、门控阈值。
2. **资产扫描**：遍历 `skills/*/SKILL.md` 与 `agents/*/SKILL.md`，采集字节数 + 最后修改时间。
3. **分类判定**（见下方规则表）。
4. **Quality gate 评估**：按三档门控输出 PASS / WARN / FAIL。
5. **产出报告**：按固定格式输出，回复 `HEARTBEAT_OK`。

## 分类判定规则

### Skills

| 类型 | 判断标准 | 状态标注 |
|------|---------|---------|
| 真实 Skill（REAL） | 文件存在 + 含实流程或实脚本 | ✅ 最近更新 / 🟡 落后 |
| 路径指引（POINTER） | 含 `本目录不是实现体，仅为路径指引` | ➡️ 指向实件，计入可用 |
| 已内化至 SOUL.md 的能力 | SOUL.md 含对应章节/关键词 | ✅ 已内化（无需独立文件） |
| 桩件（STUB） | 命中桩件特征（见下） | 🧱 桩件（不计入独立可用） |
| 引用但缺失 | SOUL/文档引用但磁盘无目录 | ❌ 引用缺失 |

**桩件特征（2026-09-14 修订）**：正文 < 1500 字节，**且**满足任一——含模板签名句 `根据功能自动识别`，或含模板页脚 `_<skill-name> skill_`。

> 旧规则（<800B 且无 `核心能力` 小节）已废：它把 `skillhub-preference`（724B 的真实策略件）误判为桩件，
> 同时漏判了带 `核心能力` 小节的 `disk-cleanup` / `bank-cnaps-query`。新规则以模板签名句/页脚为准。

**已内化至 SOUL.md 的能力清单**：
- adaptive-reasoning → SOUL.md「P1·动态推理模式」
- document-pro → SOUL.md「文档处理专家」
- global-project-index → SOUL.md「全局项目检索」（另保留技术参考副本）

### Agents

- 检查 `agents/*/SKILL.md` 最后修改时间；无文件 → ❌。
- 同时记录 `agents/*/skills/` 下已装子技能，避免把"子技能旧"误判为"Agent 缺失"。

## Quality gate（装配门控）

| 档位 | 条件 | 动作 |
|------|------|------|
| PASS | 无 ❌、无新增桩件、落后项 ≤ 5 | 仅记录 |
| WARN | 存在引用缺失，或落后项 6–15 | 输出建议清单，等用户决策 |
| FAIL | 桩件数增加，或核心链路 Skill 缺失 | 中断装配，直接上报用户 |

> **门控铁律**：桩件不计入"独立可用"计数；周报必须把真实 Skill、桩件、缺失项分开列示，禁止混算。

## 资产清单

| 文件 | 作用 |
|------|------|
| `scripts/setup-cron.json` | 周度 cron 权威配置（检查范围 / 忽略 / 阈值） |
| `skills/_stub_manifest.json` | 三态清单（REAL / POINTER / STUB）+ 同名真实副本索引 |
| `skills/_stub_ledger_20260914.md` | 逐项处置台账（已补实 / 已清理 / 待补实） |
| `scripts/make_stub_manifest.py` | 清单生成器（规则变更后重跑即可） |
| `scripts/learnings.py` | 教训库引擎（reflection-compound 共享实现） |
| `scripts/memory/` | 教训存储层（chunker / ingest / store / types） |

## 已知缺口（后续迭代）

- 无独立"装配运行器"脚本，流程目前由 cron payload 内联驱动；后续可抽为 `scripts/assemble.py`（scan → gate → report 三函数）。
- `evals/`、`hooks/`、`references/` 目录为空，待补。

---
_self-improving-compound v1.0.0 · 2026-09-14 重建_
