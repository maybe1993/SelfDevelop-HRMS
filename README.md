# 自研人事管理系统（HRMS）

> 当前交付（2026-11-29）：正式地址为 `http://47.103.70.98:8080`，计件资料、他人审核及工资接入已发布，数据库0050。服务器完整检查、Safari双账号只读复查及原资料保护通过，见[本批交付](./docs/operations/piecework-payroll-2026-11-29.md)。正式源码标签为`hrms-piecework-20261129-r9`；main另有角色敏感内容显示0051候选，尚未正式发布。所有构建和测试只在服务器运行，本地只编辑、使用Git和Safari。全项目仍按[47项待办](./docs/progress/project-todo.md)继续，以下旧日期记录保留为历史。

> 后续实施已完成（2026-10-28）：干净版本 fdb6039-20261028-r1 已启用，后端两模式各 744 项及前端 94 项通过，Safari 双账号已检查，运行密钥及旧镜像已处理。范围和证据见[部署整改交付记录](./docs/operations/deployment-release-2026-10-28.md)。下文保留此前检查范围。

> 本地继续检查（2026-10-28）：云端资料已合并；服务器源码核对及独立空库的 742 项原有测试通过，镜像复现问题仍 OPEN。浏览器以本地 Safari 为主；当前结果和限制见[本地接手报告](./docs/operations/local-takeover-results-2026-10-28.md)。下文保留各阶段的原检查范围。

自主开发的人事管理系统，覆盖 **人事管理、考勤管理、薪资管理、社保福利管理、培训管理** 五大业务模块，支持配置审批流程。系统区分**员工端**与 **HR 独立后台**，以 HR 能在页面维护业务规则为目标，部分设置参与实际计算的能力仍需补齐。

> **当前情况（2026-10-28）**：主要模块已有实现，GitHub 已保存至 W18。本次已核对上传的项目与交接资料，195 个已入库文件全部一致；服务器当前运行情况和原有测试尚未重新检查。
> 先读[接手核对结果](./docs/operations/takeover-check-results-2026-10-28.md)，了解已完成、仍有问题和待验证的内容。旧测试通过不等于全部需求已经验收。
> 项目所有页面、返回提示和文档采用[通俗文字约定](./docs/requirements/writing-guidelines.md)。

---

## 项目目标来源

完整目标见 [`IDEA.md`](./IDEA.md)。权威的范围、阶段顺序与门禁定义见 [`docs/project-master-plan.md`](./docs/project-master-plan.md)。

---

## 文档索引

### 需求（Gate 0）
| 文档 | 内容 |
|---|---|
| [`docs/requirements/PRD-v1.md`](./docs/requirements/PRD-v1.md) | 产品需求规格 |
| [`docs/requirements/user-stories.md`](./docs/requirements/user-stories.md) | 用户故事与优先级 Backlog |
| [`docs/requirements/open-questions.md`](./docs/requirements/open-questions.md) | 历史待确认事项，需结合最新交接记录核对 |
| [`docs/requirements/ai-change-governance.md`](./docs/requirements/ai-change-governance.md) | AI 变更治理红线 |

### 方案设计（Gate 1）
| 文档 | 内容 |
|---|---|
| [`docs/adr/ADR-000-phase1-baseline.md`](./docs/adr/ADR-000-phase1-baseline.md) | 阶段基线与边界 |
| [`docs/adr/ADR-001-technology-stack.md`](./docs/adr/ADR-001-technology-stack.md) | 已确认的开发方案及选择依据 |
| [`docs/design/domain-model-and-workflow.md`](./docs/design/domain-model-and-workflow.md) | 领域模型 + 业务不变式 |
| [`docs/design/rbac-and-security-design.md`](./docs/design/rbac-and-security-design.md) | 功能/数据权限 + 字段脱敏 + 审计 |
| [`docs/design/approval-engine.md`](./docs/design/approval-engine.md) | 可配置审批流引擎 |
| [`docs/design/attendance-and-import-api.md`](./docs/design/attendance-and-import-api.md) | 考勤模型 + **外部考勤数据导入接口契约** |
| [`docs/design/payroll-engine.md`](./docs/design/payroll-engine.md) | 薪资计算引擎 |
| [`docs/design/frontend-page-design.md`](./docs/design/frontend-page-design.md) | 页面设计 + **易用性规范** |
| [`docs/design/runtime-and-delivery-baseline.md`](./docs/design/runtime-and-delivery-baseline.md) | Docker Compose 拓扑、资源限额、CI、备份、发布回滚 |

### 运维与评审
| 文档 | 内容 |
|---|---|
| [`docs/operations/environment-matrix.md`](./docs/operations/environment-matrix.md) | 本地/测试/预发/生产环境矩阵 |
| [`docs/reviews/phase0-requirements-review-v1.md`](./docs/reviews/phase0-requirements-review-v1.md) | 需求评审记录 |
| [`docs/reviews/phase1-design-review-v1.md`](./docs/reviews/phase1-design-review-v1.md) | 方案评审记录 |

---

## 访问方式（测试环境）

| 地址 | 说明 |
|---|---|
| `http://47.103.70.98:8080` | HR 后台（前端 + API 同一入口） |
| `http://47.103.70.98:8080/api/docs` | API 文档（开发环境可见） |
| `/healthz` `/readyz` | 健康检查 |

默认测试账号：`admin`（**首次登录会强制改密**）。
测试环境口令见本地 `local-secrets.local.md`（不入库）。

## 本次会话确定的关键约束

1. **考勤数据外部导入**：考勤数据暂定由外部导入，系统**预留接口**给外部 App/打卡设备使用。接口需含认证、幂等、可配置字段映射、异步批次处理、对账回执。系统内不实现打卡机硬件协议。
2. **易用性与界面友好**：功能完成的同时必须兼顾可用性。列表/表单/空状态/错误提示/批量操作/长任务进度均有统一规范，并有可测的验收标准。
3. **部署与测试全部在服务器**：
   - **禁止在本地部署任何服务**（不装 Docker、不装数据库、不起 dev server、不建容器），保持本地环境干净。
   - 本地只允许：写代码、写文档、跑静态检查/类型检查/纯函数单元测试（不监听端口）。
   - 镜像构建、数据库、集成测试、E2E 全部在测试服务器以 Docker 方式执行。
   - 服务器部署统一用 docker/docker-compose，应用、数据库、中间件**全部容器化**，不在宿主机裸装服务。

---

## 测试服务器（实测，2026-10-05 只读巡检）

| 项 | 值 |
|---|---|
| 地址 | `47.103.70.98` |
| 系统 | Ubuntu 24.04.2 LTS / 内核 6.8.0-63 |
| 规格 | `ecs.e-c1m4.xlarge`（经济型，**共享 CPU**，cn-shanghai） |
| 资源 | 4 vCPU / 14 GiB 内存 / `/` 可用 27 GiB |
| 容器 | Docker 29.1.3 已安装；**docker compose 插件缺失（部署前必装）** |
| 既有服务 | 容器 `new-api-for-dev`(:43000)、宿主机 nginx(:80)、宿主机 PostgreSQL 16(仅 loopback) |

> ⚠️ 新系统必须与上述既有服务端口/卷/资源隔离，且需为所有容器设置 CPU/内存限额。
> ⚠️ 共享 CPU 规格，无性能承诺；算薪等高负载任务需错峰。

---

## 开发方案（历史记录已确认）

模块化单体：Python 3.12 + FastAPI + PostgreSQL 16 + Celery/Redis + React 18 + Ant Design 5 + Nginx（全部容器化）。

详见 [`docs/adr/ADR-001-technology-stack.md`](./docs/adr/ADR-001-technology-stack.md)。

---

## 交付波次

`W0 工程基座 → W1 系统基座 → W2 审批引擎 → W3 人事 → W4 考勤 → W5 薪资 → W6 社保 → W7 培训 → W8 员工端 → W9 集成验收`

每个波次：真实跑测试 → 服务器 Docker 环境验证 → 写交付记录三件套 → 状态置 `review-required` → 等用户评审。**代码写完 ≠ 完成。**

---

## 安全与凭据

- **绝不向仓库提交任何凭据**：服务器口令、数据库口令、密钥、真实员工数据。
- `.gitignore` 已覆盖 `.env`、`*.sql`、`*.csv`、`*.xlsx`、密钥与备份文件；已实测验证生效。
- 提交前自检：

```bash
git diff --cached --name-only | grep -E "\.env|\.sql|\.csv|\.xlsx|secret|password|key|backup"
```

- 提交后用 `gh api` 读回校验远程内容干净。
