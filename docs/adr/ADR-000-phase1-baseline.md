# ADR-000：阶段 1 基线与边界

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`docs/project-master-plan.md`、`IDEA.md`

---

## 1. 阶段目标

产出**可评审的需求与方案文档集**，作为后续开发的唯一依据。

## 2. Gate 2 边界（本阶段做什么/不做什么）

| 允许 | 禁止 |
|---|---|
| 写需求/方案/进度文档 | 写业务代码（`app/`、`src/`） |
| 服务器**只读**资源巡检 | 服务器写入/安装/部署 |
| 提交本地 Git | 创建远程仓库（**已完成**，见 §4） |

---

## 3. 决策台账

| # | 决策 | 标签 | 依据 |
|---|---|---|---|
| 1 | 技术栈 = Python 3.12 + FastAPI + PG16 + Celery/Redis + React 18 + AntD 5 | ✅ **confirmed** | 用户「按你认为最合适的来就行」 |
| 2 | 模块化单体（非微服务） | ✅ **confirmed** | ADR-001，共享 CPU 服务器 + 事务一致性需求 |
| 3 | 规则公式用受限 DSL，**禁 eval** | ✅ **confirmed** | 安全底线；HAP 前序教训 |
| 4 | 全部容器化部署 | ✅ **confirmed** | IDEA.md 强制；且服务器已有 Docker |
| 5 | 本地不部署任何服务 | ✅ **confirmed** | 用户明确要求 |
| 6 | 月工作日 **21.71**（可配置） | ✅ **confirmed** | 用户 2026-10-05 |
| 7 | 加班 1.5 / 2 / 3 倍 | ✅ **confirmed** | 用户 2026-10-05 |
| 8 | 年薪**逐人**可配置 | ✅ **confirmed** | 用户 2026-10-05 |
| 9 | 考勤外部导入 + 预留接口 | ✅ **confirmed** | 用户明确要求 |
| 10 | GitHub `maybe1993/SelfDevelop-HRMS`（私有） | ✅ **confirmed** | 用户提供 |
| 11 | 个税减除费用按已任职月数 | ⚠️ **recommended** | 待财务确认 |
| 12 | 病假支付比例表初值 | ⚠️ **evidence pending** | 待 HR 提供 |
| 13 | 部门经理可见下属薪资金额 | ⚠️ **evidence pending** | 待 HR 确认 |
| 14 | 预发布/生产环境信息 | ⏸️ **still unresolved** | 用户未提供 |

---

## 4. 本阶段产出

| 文档 | 门禁 |
|---|---|
| `docs/project-master-plan.md` | — |
| `docs/requirements/PRD-v1.md` | Gate 0 |
| `docs/requirements/user-stories.md` | Gate 0 |
| `docs/requirements/open-questions.md` | Gate 0 |
| `docs/requirements/traceability-matrix.md` | Gate 0 |
| `docs/requirements/ai-change-governance.md` | Gate 0 |
| `docs/operations/environment-matrix.md` | Gate 0 |
| `docs/adr/ADR-000` / `ADR-001` | Gate 1 |
| `docs/design/*.md`（7 份） | Gate 1 |
| `docs/reviews/phase0-requirements-review-v1.md` | Gate 0 |
| `docs/progress/project-progress-v1.md` | — |

**远程仓库**：`https://github.com/maybe1993/SelfDevelop-HRMS`（私有，已推送，`gh api` 读回验证无凭据）。

---

## 5. 交接 Gate 2 的条件

进入开发需**同时**满足：

1. ✅ 技术选型已确认（**已满足**）
2. ⬜ 用户明确下达「开始开发」
3. ⬜ Gate 0 需求评审通过
4. ⬜ 阻断项中影响开工的部分已澄清

---

## 6. 优先级

`IDEA.md` > 主计划 > 本 ADR > 各设计文档 > 进度快照。
冲突时以上位者为准，并**修正下位者**而非保留冲突版本。