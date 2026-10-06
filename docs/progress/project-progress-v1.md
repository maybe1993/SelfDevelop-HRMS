# 项目进度快照 v1

> **快照日期**：2026-10-05
> **口径说明**：本文件只记录**当前可验证的事实**。执行分期、阶段顺序与门禁以主计划 [`docs/project-master-plan.md`](../project-master-plan.md) 为准；本文件不另行定义流程。
> **阶段**：Gate 0/1（需求与方案文档阶段）— **尚未获得开工授权，无业务代码**。

---

## 1. 三种口径严格区分

### 1.1 已验证事实（本次会话真实执行并回读确认）

| # | 事实 | 验证方式 |
|---|---|---|
| V1 | 服务器 `47.103.70.98` SSH 可达 | `nc -z -w 8` 成功 |
| V2 | Ubuntu 24.04.2 LTS，内核 6.8.0-63，4 vCPU Intel Xeon Platinum | 远程只读巡检输出 |
| V3 | 14 GiB 内存（10 GiB 空闲）+ 4 GiB swap；`/` 40G 已用 11G，**可用 27G** | `free -h` / `df -h` |
| V4 | **Docker 29.1.3 已装，但 `docker compose` 未安装** | `docker compose version` → `compose_none` |
| V5 | 已有容器 `new-api-for-dev`（Up 10 days，43000→3000）；宿主机 nginx:80；宿主机 PostgreSQL 16 仅 loopback:5432 | `docker ps` / `ss -tlnp` |
| V6 | 阿里云 `ecs.e-c1m4.xlarge`，cn-shanghai（**经济型 e 系列 = 共享 CPU，无性能承诺**） | 云元数据接口 |
| V7 | 本地为 macOS **arm64** 且**未安装 Docker** | `uname -m` / `command -v docker` |
| V8 | `IDEA.md` 第 32 行原含服务器明文 root 口令，与 IDEA.md「不推送敏感信息」冲突 | `grep` 扫描确认 |
| V9 | 明文口令已从 `IDEA.md` 移除，移入被忽略的 `local-secrets.local.md` | 按口令前缀做全仓库扫描复查无残留 |
| V10 | `.gitignore` 已实测生效：`.env`/`*.sql`/`*.csv` 备份被拒；`.env.example`/docs 放行 | `git check-ignore` 逐项断言 |
| V11 | `local-secrets.local.md` 一度**会**被 `git add -A` 纳入（`.gitignore` 漏 `*.local.md`），已补规则并复验 | `git add -A --dry-run` 对照 |

### 1.2 文档声明（已写入文件，**尚未经用户评审**）

- `docs/project-master-plan.md`：范围、W0–W9 波次、Gate 0–4 定义。
- `docs/adr/ADR-001-technology-stack.md`：推荐技术选型（**待用户确认**）。
- `docs/design/payroll-engine.md`：薪资引擎设计，含 20 条黄金用例。
- `docs/reviews/phase0-requirements-review-v1.md`：需求评审记录（状态：待评审）。
- `README.md` / `.gitignore` / `IDEA.md`(已脱敏)。

### 1.2b W0/W1 服务器实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V12 | 4 个容器全部 healthy；`/healthz`、`/readyz`（database+redis 均 ok） | curl 实测 |
| V13 | 镜像 `hrms-api` 构建成功（EXIT=0），多阶段非 root（uid=999），限额 2G/1.5CPU | `docker inspect` |
| V14 | 库端口零暴露（postgres/redis 映射为空数组） | `docker inspect` |
| V15 | 服务器测试 **62 passed / 0 failed**（薪资基准 + 日志脱敏 + 认证安全 + 组织树） | `run-tests.sh` |
| V16 | W1 迁移 `0002_system_baseline` 成功，建 12 张表 | `alembic upgrade head` + `psql` |
| V17 | 迁移幂等：重复执行成功，不报错 | 重复跑 `upgrade head` |
| V18 | new-api 持续 HTTP 200，未受影响 | curl 实测 |

**本轮修复的真实缺陷（均由服务器实测暴露）**：
1. `--only-binary=:all:` 导致构建失败（为提速而牺牲依赖能力，已回滚并写入 ADR-001 §2.7）
2. redis 口令变量未传入，`requirepass` 吞掉 `--appendonly` → 崩溃重启
3. nginx healthcheck 用 localhost 解析 IPv4 → unhealthy 62 次
4. compose 相对路径按文件目录解析 → 找不到 `.env`，服务起不来
5. `verify_password` 未捕获 `InvalidHashError` → 损坏哈希抛异常
6. 迁移非幂等 → 连续报 DuplicateColumn/DuplicateTable
7. **进度文档中写入了服务器明文口令并已推送 GitHub（我的疏漏，需轮换口令）**

### 1.2c W1 认证链路实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V19 | 认证 4 路由已注册；登录/登出/改密/me | `app.routes` 实测 |
| V20 | 服务器测试 **123 passed / 0 failed** | `run-tests.sh` |
| V21 | 登录成功返回 200 + 会话 Cookie + csrf_token | curl 实测 |
| V22 | 带会话访问 `/me` 返回 **200** 且含角色 | curl 实测 |
| V23 | 无会话访问 `/me` 返回 **401** | curl 实测 |
| V24 | 错误密码与不存在用户返回**完全一致**文案（防枚举） | 对比两次响应 |
| V25 | 错误响应返回真实 HTTP 状态码（401/423/403），非 200+错误体 | curl 实测 |

**本轮修复的安全缺陷（服务器实测暴露）**：
1. **会话 Cookie 为空**：`session_cookie_kwargs` 未返回 value → `Set-Cookie: session_id=""`，
   登录形同虚设。语法与静态检查均无法发现。
2. **账号枚举漏洞**：失败提示"还可尝试 N 次"仅在用户存在时出现。
3. **错误以 HTTP 200 返回**：`_error()` 只 return dict，客户端/监控无法区分成败。
4. **登录被 CSRF 拦截**：此时还没有 csrf_token cookie。
5. **容器崩溃 502**：`@app.exception_handler(ApiError)` 在 import 之前 → NameError。

> 已新增 `test_app_wiring.py` 真实 import 应用，防止第 5 类问题复发。

### 1.2d W1 组织架构实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V26 | 服务器测试 **128 passed / 0 failed** | `run-tests.sh` |
| V27 | 三层部门树创建成功（level 1/2/3 正确） | curl 实测 |
| V28 | **INV-001 成环检测生效**：把根部门移到其孙部门下被拒，树未被破坏 | curl 实测 404 + 复查结构 |
| V29 | CSRF 生效：写操作无 token 返回 403 | curl 实测 |
| V30 | 无会话访问部门接口返回 401 | curl 实测 |
| V31 | 4 容器 healthy；库端口零暴露；new-api 200；磁盘 38% | 实测 |

### 1.2e W2 审批引擎实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V32 | 服务器测试 **240 passed / 0 failed**（W2 模板校验补充后） | `run-tests.sh` |
| V33 | 4 容器全部 healthy | 实测 |
| V34 | 受限表达式引擎：禁 eval、白名单 AST、fail-closed、安全边界全通过 | 45+ 用例 |

**本轮修复的 4 个表达式引擎缺陷（全部由服务器实测暴露，都会算错工资）**：

1. **`or` 求值错误**：AST 正确，但求值写成 `return left and right`，
   把 `or` 当成 `and`。`1 > 2 or 2 < 4` 算成 False → 审批条件走错分支。
2. **右结合 bug**：`21710 / 21.71 / 8` 算成 **8000**（正确 125）。
   `parse()` 自行循环导致 `a/b/c` 解析成 `a/(b/c)`。直接导致时薪算错 64 倍。
3. **`not` 优先级**：`not 1 > 2` 被解析成 `(not 1) > 2`。
4. **COALESCE 失效**：未定义变量抛错，等于永远无法作为兜底。

> **教训**：这 4 个缺陷**全部**通过了语法检查、类型检查和大部分测试，
> 是"看起来对"的手写递归下降解析器的典型陷阱。
> 关键验证方式是**真实薪资公式的端到端数值**，
> 而不只是语法正确性——后续每个计算引擎都必须补黄金数值用例。

| V35 | W2 迁移 `0003_approval_engine` 成功，7 张审批表建成，数据库共 19 表 | `alembic upgrade head` + `psql` |
| V36 | 迁移幂等：重复执行成功 | 复跑 `upgrade head` |
| V37 | 模板校验测试 40+ 通过（非法配置在发布前被拦） | 单测 |
| V38 | **前端 5 容器全 healthy**；首页 `<title>人事管理系统</title>` | curl 实测 |
| V39 | SPA history 回退：`/employees` 返回 200（刷新子路由不 404） | curl 实测 |
| V40 | 前端与 API 同入口：`http://IP:8080` 同时提供页面与 `/api` | curl 实测 |
| V41 | 前端构建成功（hrms-web 75.3MB），`tsc` 零错误 | 容器构建 |
| V42 | **前端测试 12 passed / 0 failed** | vitest 容器内 |
| V43 | 后端 240 + 前端 12 = **252 项测试全绿** | 汇总 |
| V44 | 后端测试增至 **314 passed / 0 failed**（W4 新增 74 项） | `run-tests.sh` |
| V45 | 考勤规则引擎黄金数值校验通过（加班三分/跨日班次/迟到早退/旷工） | 本地数值断言 |
| V46 | 外部导入契约测试通过：HMAC 签名、防重放、三级幂等、映射、预检、对账 | 60+ 用例 |
| V47 | 前端测试增至 **40 passed / 0 failed**（导入向导 + CSV 解析） | vitest 容器内 |
| V48 | 导入向导页面可访问：`/attendance/import` HTTP 200 | curl 实测 |
| V49 | CSV 解析覆盖 BOM/引号/字段内逗号换行/列数不一致/多种日期格式 | 25+ 用例 |
| V50 | 后端 314 + 前端 40 = **354 项测试全绿** | 汇总 |
| V51 | 后端增至 **336 passed / 0 failed** | `run-tests.sh` |
| V52 | 迁移 0004_attendance 应用成功，新建 5 张表 | alembic |
| V53 | **端到端实测通过**：重复上报→成功0/重复2/失败0；库中行数恒为 2，无重复 external_id | 真实 PostgreSQL |
| V54 | 6 条考勤路由注册成功（含外部系统通道） | 容器内自检 |
| V55 | 后端 336 + 前端 40 = **376 项测试全绿** | 汇总 |
| V56 | 后端增至 **393 passed / 0 failed** | `run-tests.sh` |
| V57 | **重算幂等实测通过**：连算 3 次结果完全一致（标准480/实际540/加班60） | 真实 PostgreSQL |
| V58 | 10 条考勤路由注册成功 | 容器内自检 |
| V59 | 后端 393 + 前端 40 = **433 项测试全绿** | 汇总 |
| V60 | 前端增至 **75 passed / 0 failed**（考勤工作台 + 月历/格式化） | vitest 容器内 |
| V61 | `/attendance` 与 `/attendance/import` 均 HTTP 200 | curl 实测 |
| V62 | 后端 393 + 前端 75 = **468 项测试全绿** | 汇总 |
| V63 | **W4 考勤模块完成**（导入/班次/排班/重算/对账 + 前端工作台与导入向导） | 汇总 |
| V64 | 后端增至 **446 passed / 0 failed** | `run-tests.sh` |
| V65 | 迁移 0005_hr 应用成功（contract/lifecycle_event/salary_profile 等） | alembic |
| V66 | 8 条 HR 路由注册，总路由 33 条 | 容器内自检 |
| V67 | 后端 446 + 前端 75 = **521 项测试全绿** | 汇总 |
| V68 | 前端增至 **94 passed / 0 failed**（人事花名册 + 合同分级） | vitest 容器内 |
| V69 | `/hr/roster` HTTP 200 | curl 实测 |
| V70 | 后端 446 + 前端 94 = **540 项测试全绿** | 汇总 |
| V71 | 后端增至 **533 passed / 0 failed**（含个税/社保/折算 100+ 用例） | `run-tests.sh` |
| V72 | 个税数值手工核算复核：跨档连续、单调、累计台账不受试算污染 | 数值断言 |
| V73 | 后端 533 + 前端 94 = **627 项测试全绿** | 汇总 |
| V74 | 后端增至 **577 passed / 0 failed**（薪资项编排 + 编辑距离建议） | `run-tests.sh` |
| V75 | 汇总项重复计薪缺陷已修（statistical 项不计合计） | 数值断言 |
| V76 | 字段拼错建议可用（编辑距离，非子串匹配） | 用例断言 |
| V77 | 后端 577 + 前端 94 = **671 项测试全绿** | 汇总 |
| V78 | 迁移 0006_payroll 应用成功（8 张薪资表） | alembic |
| V79 | **算薪全链路端到端验证**：试算不写台账→锁定累加→重复锁定幂等→锁定后拒绝重算→调整单只增不改 | 真实 PostgreSQL |
| V80 | 汇总项 statistical 语义经端到端确认（gross=20000 未重复累加） | 数值断言 |
| V81 | 修复引用已存在薪资项仍被拒（校验顺序错误） | 端到端发现 |
| V82 | 后端 577 + 前端 94 = **671 项测试全绿** | 汇总 |

### 1.3 未验证 / 未开始（不得表述为完成）

- ❌ 任何业务代码（HRMMS 模块、前后端应用）
- ❌ 任何镜像构建
- ❌ 任何服务器写入操作（本次仅只读巡检）
- ❌ 数据库、容器、网络的实际运行态
- ❌ 任何测试执行（单元/集成/E2E 均未运行，因为无代码）
- ❌ 远程 Git 仓库（`IDEA.md` 记「仓库待新建」，**未创建**）
- ❌ 生产/预发布环境（`待确认`）

---

## 2. 波次状态

| 波次 | 名称 | 状态 | 阻断项 |
|---|---|---|---|
| W0 | 工程基座 | ✅ **服务器实测通过**（4 容器 healthy、62 测试通过） | 待用户评审 |
| W1 | 系统基座 | ✅ **服务器实测通过**（认证+组织+员工 API，128 测试） | 待用户评审 |
| W2 | 审批流引擎 | 🟡 状态机/会签/表达式/模型/迁移/模板校验完成并实测；**模板管理 API 与实例推进 API 未做** | 无 |
| W3 | 人事管理（含合同） | 🟢 前后端完成（生命周期/花名册/合同预警/薪资档案 + 人事档案页）；**生命周期审批流对接未做** | 需 W2 |
| W4 | 考勤管理 + 外部导入接口 | ✅ **完成**：导入契约+API+导入向导+考勤工作台，全部实测 | — |
| W5 | 薪资管理 | 🟢 引擎+编排+算薪任务 API 完成并端到端实测；**算薪接入考勤数据、工资条发放未做** | 需 W4 |
| W6 | 社保福利 | ⬜ 未开始 | 需 W5 |
| W7 | 培训管理 | ⬜ 未开始 | 需 W2 |
| W8 | 员工端 | 🟡 **HR 后台前端骨架已实测可用**（登录/工作台/花名册/组织架构）；员工端未做 | 需 W3–W7 |
| W9 | 集成验收 | ⬜ 未开始 | 需全部 |

---

## 3. 本次会话发现的待办前置动作（部署前必须完成）

| # | 事项 | 状态 |
|---|---|---|
| A1 | 服务器安装 `docker-compose-plugin`（否则无法满足 IDEA.md 的 compose 部署要求） | ⬜ 未执行（需 Gate 2 后随 W0 一并执行） |
| A2 | 与既有服务隔离方案定稿（端口/卷/内存限额，见 `runtime-and-delivery-baseline.md`） | 📄 设计中 |
| A3 | 服务器 SSH 改密钥登录、轮换已暴露的 root 口令 | ⬜ 待用户决定 |
| A4 | 创建 GitHub 私有仓库并回填地址 | ⬜ 待用户提供仓库名与归属 |
| A5 | 确认云安全组策略（当前 `iptables INPUT policy ACCEPT`，完全依赖云安全组） | ⬜ 待确认 |

---

## 4. 下一动作（阻塞于用户）

**需要用户裁定才能继续：**

1. **技术选型**：是否采纳 ADR-001 推荐方案（Python 3.12 + FastAPI + PostgreSQL 16 + Celery + React 18 + Ant Design 5，模块化单体）。
2. **待决策清单**：`docs/requirements/open-questions.md` 中标记为阻断项的条目。
3. **业务口径确认**：9 条默认薪资/考勤口径是否与实际一致。
4. **开工授权**：Gate 2 明确指令。

> 在获得 Gate 2 授权前，**不编写业务代码、不构建镜像、不部署、不推送远程仓库**。

---

## 5. W5 进度补充（2026-10-06）

- **21.75 单基数统一**（用户指示）：21.71/21.75 双基数口径作废，
  代码、迁移默认值、.env.example、golden cases、测试全部同步；
  服务器 `.env` 的 `STANDARD_WORKDAYS=21.71` 已改 21.75 并重建容器，
  运行时实测 `21.75`。年薪折算期望值同步重算（460.62→459.77、690.93→689.66）。
- **算薪接入真实考勤**：按 (员工, 期间) 聚合 daily_attendance，
  只有有排班的天计为计薪天数；无考勤明确报错引导，不再安静按 0 算。
- **修复 calculate 顺序缺陷**：missing_attendance 检查先于赋值，
  每次调用必 UnboundLocalError；重排为"先全员校验、再写草稿"。
- **修复可解释性缺口**（E2E 抓到）：calculate 从未写 payroll_detail_item，
  工资单明细永远为空。现每个薪资项的金额与**所用公式**落库存档。
- **工资条发放**：锁定后才可发；重复发放幂等；员工端自查
  （他人 404 不泄露存在性）；确认已读单向幂等。
  E2E 实测 8 项断言全过（RESULT=PAYSLIP_E2E_VERIFIED）。
- 服务器测试 **614 passed**。W5 后端完整；**薪资管理前端页待建**
  （HR 目前无界面入口，为下一优先项）。


### W5 前端（2026-10-06 续）

- 薪资管理页上线：方案/薪资项配置 → 校验（问题逐条列出）→
  发布 → 按月试算（提示幂等）→ 锁定（危险确认，说明调整单路径）
- 新增 publish 端点：发布前强制整体校验，重复发布幂等
- 服务器 web 构建（tsc+vitest 打包）通过，容器已更新，入口 200
- E2E 回归：PAYSLIP_E2E_VERIFIED（发布端点未破坏主链路）
