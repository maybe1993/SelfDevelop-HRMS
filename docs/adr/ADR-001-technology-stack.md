# ADR-001：技术选型

> **状态**：✅ **已确认（2026-10-05）** — 用户答复「技术选型按你认为最合适的来就行」，采纳本 ADR 推荐方案
> **日期**：2026-10-05
> **关联**：主计划 `docs/project-master-plan.md`、`IDEA.md` 项目要求第 1 条

---

## 1. 决策摘要（推荐方案）

| 层 | 选型 |
|---|---|
| 架构形态 | **模块化单体（Modular Monolith）** 单体部署、内部按领域模块隔离 |
| 后端语言/框架 | **Python 3.12 + FastAPI** + Pydantic v2 + SQLAlchemy 2.0 + Alembic |
| 数据库 | **PostgreSQL 16**（容器） |
| 规则/计算引擎 | 自研 **受限表达式 DSL**（AST 白名单求值，禁 `eval`） |
| 异步任务 | **Celery + Redis 7**（定时预警、月度算薪、导入解析、报表） |
| 前端 | **React 18 + TypeScript + Ant Design 5** + Vite + TanStack Query |
| 反向代理 | **Nginx**（容器）统一入口 `/api` + SPA 静态托管 |
| 身份认证 | 服务端 Session（HttpOnly Cookie）+ 双提交 CSRF Token + Argon2id |
| 对象存储 | 本地卷（附件），预留 S3/MinIO 适配接口 |
| 容器化 | Docker + **docker compose**（全部服务容器化，含数据库/Redis/Nginx） |
| CI | GitHub Actions（lint/typecheck/unit/契约/镜像构建） |
| 测试 | pytest / Playwright / k6，均在服务器容器内执行 |

---

## 2. 选型理由（逐条对应 IDEA.md 与实测约束）

### 2.1 模块化单体，而非微服务

- 五大模块（人事/考勤/薪资/社保/培训）**事务一致性要求极高**：算薪要同时读考勤结果、社保基数、薪资档案，且必须原子一致。微服务会把这类需求变成分布式事务，代价远大于收益。
- 服务器仅 4 vCPU / 14 GiB，**且为共享 CPU 经济型规格**（`ecs.e-c1m4`）。微服务的容器开销与服务治理（注册中心、网关、配置中心、链路追踪）会直接压垮这台机器。
- 单体部署 = 一套镜像、一套 compose、`docker compose up` 即可，符合 IDEA.md 的部署要求且运维成本最低。
- **边界不清的代价**：模块间只允许通过显式服务接口 + 领域事件通信，禁止跨模块直接写对方表；为将来可能的拆分预留 `app/modules/<domain>/` 目录边界与 ID 命名空间隔离。

### 2.2 FastAPI（Python）而非 Node/Java/Go

| 候选 | 评价 |
|---|---|
| **Python + FastAPI** ✅ | 薪资计算涉及大量 `Decimal` 精度与四则/累进计算，Python 生态最强；规则 DSL 解析器实现成本低；**用户既有项目已验证该栈**（接口开发项目管理系统 = FastAPI + React + AntD），团队熟悉、踩坑经验可复用；OpenAPI 自动生成，前端类型可由 OpenAPI 自动生成，避免手写契约漂移 |
| Node/NestJS | 前端同语言、类型共享更顺；但 `Decimal` 与日期/区间计算的成熟度不如 Python；薪资计算代码可读性较差 |
| Java/Spring | 生态最重，4 vCPU 经济型机器构建与运行压力大；样板代码多，开发速度慢 |
| Go | 部署轻，但规则引擎与计算表达力弱，薪资 DSL 实现成本高 |

### 2.3 PostgreSQL 而非 MySQL

- `NUMERIC(18,4)` 精确小数、**窗口函数**（累计预扣个税、累计工时统计）、**递归 CTE**（组织架构树、排班日历展开）、`JSONB`（规则参数、导入原始行留痕）、部分索引与物化视图（报表）——薪资与复杂考勤场景直接受益。
- `EXCLUDE` 约束 + 排他锁可强制"同一员工同一时段不可重复排班""同一幂等键不可重复导入"。
- 数组/枚举/触发器支持规则版本化的审计与软删除。

### 2.4 规则引擎：自研受限 DSL，**禁止动态执行管理员输入的公式**

IDEA.md 要求"薪资计算公式、计算顺序可配置"。但**直接 `eval()` 管理员输入的字符串等于开远程代码执行漏洞**，且用户此前在明道云 HAP 薪资项目上已因"动态工作流"吃过亏（见 `hap-payroll-operations` 技能结论：*Never dynamically execute administrator-entered formula text*）。

**采用的方案**：
- 公式用 **受限表达式 DSL** 表达，由 **Pratt Parser 手写解析 → AST → 白名单求值器** 执行。
- AST 节点类型白名单：数字、字符串、字段引用（白名单字段表）、算术/比较/逻辑运算、条件表达式 `IF`、函数白名单（`ROUND/MAX/MIN/ABS/IF/COALESCE/SUM/DAYS/HOURS`）。
- **静态校验**：解析期校验字段是否存在、类型是否匹配、是否引用了未发布的薪资项、是否成环（薪资项依赖图）。校验不通过禁止发布。
- 求值器**不接触 Python `eval`/`exec`**，只遍历 AST；单次求值有超时与步数上限。
- 计算顺序（薪资项 DAG）配置化，发布时做拓扑排序与环检测。
- 每次算薪**快照**输入数据与解析后的规则版本/参数，保证历史工资可解释（沿用 HAP 项目已验证的"快照 + 锁定 + 仅调整"模型）。

### 2.5 前端 React + Ant Design 5

- IDEA.md 要求 HR 后台面对大量表格/表单/批量操作 → AntD 企业级组件最匹配（Table/Form/Transfer/Tree/Steps/Descriptions 开箱即用）。
- 用户既有项目已用 React + AntD + Vite + TanStack Query + Playwright，**心智模型与工程实践可直接复用**。
- TypeScript + 由后端 OpenAPI 生成的类型，杜绝前后端字段不一致。
- **易用性落地**：统一列表页/表单页规范（见 `docs/design/frontend-page-design.md`）、空状态、加载骨架、批量操作、错误可读文案、危险操作二次确认、响应式（员工端移动优先）。

### 2.6 部署：全部容器化，含数据库

> **关于「不用 Docker」的核实结论（2026-10-05）**：用户提出「若服务器原来没有 docker、new-api 不在 docker 里，则本次也不用 docker」。**实测该前提不成立**——服务器已安装 Docker v29.1.3，且 new-api 正运行于 Docker 容器 `new-api-for-dev`（43000→3000）。加之 `IDEA.md` 明确要求统一采用 Docker/docker-compose，故仍采用容器化方案，并通过对齐端口、设置内存/CPU 限额确保**不影响 new-api 使用**。

IDEA.md 明确"应用、数据库、中间件均以容器运行，不得在宿主机裸装服务"。因此 compose 内含 `postgres`、`redis`、`api`、`worker`、`nginx`、`web`。宿主机只装 Docker + compose 插件（必要宿主机依赖）。

---

## 3. 关键取舍与已知代价（诚实列出）

| 取舍 | 代价 | 缓解措施 |
|---|---|---|
| 模块化单体 | 单体故障域大；单进程内存随模块增长 | 独立 worker 进程承载算薪/导入；模块间禁止跨写；后续可按模块拆分 worker |
| Python 计算性能 | 算薪为 CPU 密集，10k 人月度算薪若纯 Python 循环可能偏慢 | 批量向量化（SQL 聚合 + pandas 分组）；算薪任务异步化 + 进度反馈；worker 独立扩缩容 |
| 自研 DSL | 需自己实现/维护解析器与校验，工作量约 2–3 人日 | 范围严格受限，不做通用编程语言；写足单元测试（解析、校验、求值、环检测） |
| AntD 体积 | 大表格页面首屏偏重 | 路由级懒加载；`npm run build` 关注包体积告警；生产禁 sourcemap |
| 共享 CPU 经济型服务器 | 构建慢、算薪高峰可能抢占 `new-api` | 为所有新容器设 CPU/内存限额；构建用 BuildKit 缓存 + 定时构建；算薪低峰调度 |

---

## 4. 资源预算（对 4 vCPU / 14 GiB 实测值）

| 容器 | CPU 上限 | 内存上限 | 说明 |
|---|---|---|---|
| postgres | 2.0 | 3 GiB | `shared_buffers=1GB` |
| redis | 0.5 | 768 MiB | `--maxmemory 512mb` |
| api | 1.5 | 2 GiB | 2 worker |
| worker | 1.0 | 2 GiB | Celery |
| nginx | 0.5 | 256 MiB | — |
| web | 0.2 | 128 MiB | 静态 |
| **合计上限** | **5.7（超出 4 vCPU，靠限额节流）** | **≈8.2 GiB** | 宿主机还剩 ~5 GiB 给 `new-api` + OS |

> 磁盘仅 27 GiB 可用：**必须**配置日志轮转（`json-file max-size=10m max-file=3`）、PostgreSQL 数据卷上限、`docker image prune` 定时任务、WAL 归档策略。

---

## 5. 未决事项（Gate 1 需用户裁定）

> **2026-10-05 更新**：第 1 项（技术选型）已由用户授权裁定，采纳本方案；第 3 项（DSL 表达力边界）按本 ADR §4 安全底线执行，不再另行征求意见。

1. ~~**技术选型是否采纳本方案**~~ ✅ **已裁定：采纳**（若倾向 Node 或 Java，请指出，我按同标准改写 ADR）。
2. **认证方式**：推荐服务端 Session + Cookie；是否需要"企业微信/钉钉/飞书扫码登录"？（默认不做，预留接口）
3. **规则 DSL 的表达力边界**：本方案不支持管理员写任意代码（安全底线）。是否接受"受限表达式 + 函数白名单"作为配置化上限？
4. **待办/消息通知渠道**：站内待办中心为默认；是否需要邮件/企业 IM 推送（需外部服务凭据）？
5. **前端语言**：UI 文案默认**简体中文**；是否需要中英切换？
6. **远程 Git 仓库**：`IDEA.md` 写"仓库待新建"。请指定仓库名与归属（个人/组织），或确认由我创建私有仓库。