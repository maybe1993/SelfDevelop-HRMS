# 全部保存入口的权限静态核对

本次从真正的整合代码 `ae16fe153428ad90834746a7e11593b09f09690e` 核对，未使用主目录的旧应用，也未修改应用、测试、共用测试工具。只阅读代码、梳理调用关系及保存出处，没有运行本地或服务器测试。

关键结论：原有专项清单不能代表所有保存入口已经检查完。本次另列出 **37 个需要实际验证的入口**，以及 **6 个已有部分保护、仍需补查的账号角色入口**。这两个数字是接口数量，不是项目原 47 项待办的新编号，也不是已确认漏洞数。

## 清单范围与计数

检查 `apps/api/app/api` 的 37 个 Python 文件。共找到 139 个直接调用 `commit` 的函数，其中 137 个为路由函数，另 2 个为共用写入函数。沿调用关系补上 16 个间接提交路由后，共有 153 个数据库业务或认证写入路由。

| 分类 | 路由数 | 本次含义 |
| --- | ---: | --- |
| 已有专项或本轮修复，先排除重复 | 99 | 包括培训管理、社保、组织人事、流程管理、班次和重算、24 类设置、请假 8 项、加班 8 项及工资 9 项；不表示最终同版已经验证通过 |
| 已有当前经办登录锁和版本复核 | 9 | 保持原有顺序，不重复加锁；见下文出处 |
| 尚未找到当前经办的保存认证复核 | 37 | 只属于静态待验，须用真实登录及数据库等待检查 |
| 账号角色管理的部分保护 | 6 | 已检查排队后版本，但还需核对后续等待和会话有效性 |
| 独立认证边界 | 2 | 登录本身、外部设备 HMAC 导入，不能机械套用 HR 角色流程 |

另有 18 个使用 POST 或 DELETE 的入口只做预览、校验或 Redis 退出登录，不计为数据库业务保存。完整方法、路径、函数、提交行、分类和来源指纹见 `full-api-write-static-inventory-20261201.json`，包含所有 139 个直接提交函数及所有 171 个上述路由。

## 判断口径

入口的 `CurrentPrincipal` 会检查一次真实登录，但它只代表进入请求时的状态。`require_manager`、员工范围判断、考勤输入事务锁、员工行锁和审批单行锁，都不能单独证明等待期间被收权后仍会拒绝保存。

确认已有保护时，须看到当前经办的 `current_login(..., lock=True)` 实际复核 Redis 会话、账号状态和登录版本，并保持当前 User 行锁到本次提交。真实登录产生的 `principal.session_version` 是整数；旧模拟测试分支不作为真实认证的证明。

审批完成服务锁的 `inst.applicant_id` 是申请人，不一定是当前审批人。即便本人发起时两者相同，锁到 User 后若只核员工绑定或在职状态、未比较本次登录版本，也不能算复核了当前角色权限。以下 37 项均按这个口径保留待验。

## 37 个静态待验入口

### 考勤归属、核对版本和执行方案：12 项

这组均在入口调用 `rule_versions.require_manager`；该函数只检查已有 Principal 的 `attendance:write` 和全公司范围，不调用保存认证复核。保存及启停服务中的锁用于考勤输入、原设置、版本、员工和事件，`actor` 只用于记经办 ID。

调用链已分别核对 `services/day_policies.py`、`public_outing_versions.py`、`exempt_versions.py`、`outing_execution.py`、`trip_execution.py`、`exempt_execution.py`、`public_attendance_execution.py`。不因为部分服务先拿了原规则行锁，就把它当作当前经办 User 锁。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/attendance/settings/day-policies` | `day_policies.py:55 save` |
| `POST /api/v1/attendance/settings/day-policies/{version_id}/{kind}` | `day_policies.py:68 action` |
| `POST /api/v1/attendance/exempt-execution` | `exempt_execution.py:41 create` |
| `POST /api/v1/attendance/exempt-execution/{version_id}/actions` | `exempt_execution.py:49 action` |
| `POST /api/v1/attendance/exempt-review-versions` | `exempt_versions.py:57 create` |
| `POST /api/v1/attendance/outing-execution` | `outing_execution.py:41 create` |
| `POST /api/v1/attendance/outing-execution/{version_id}/actions` | `outing_execution.py:49 action` |
| `POST /api/v1/attendance/public-attendance` | `public_attendance.py:53 create` |
| `POST /api/v1/attendance/public-attendance/{version_id}/actions` | `public_attendance.py:63 action` |
| `POST /api/v1/attendance/public-outing-rule-versions` | `public_outing_versions.py:51 create` |
| `POST /api/v1/attendance/trip-execution` | `trip_execution.py:41 create` |
| `POST /api/v1/attendance/trip-execution/{version_id}/actions` | `trip_execution.py:49 action` |

### 排班限制及工时预警的具名版本：10 项

五个模块均为 `require_manager → lock_sources → 来源/范围/已有排班或启用冲突检查 → 新版本或事件 → commit`。所调用的日历、期限、重叠、周和周期服务未复核当前经办登录。原设置的 24 项修复不自动覆盖这些独立版本入口。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/attendance/settings/calendar-restriction-versions` | `schedule_calendar.py:91 create` |
| `POST /api/v1/attendance/settings/calendar-restriction-versions/{version_id}/action` | `schedule_calendar.py:123 action` |
| `POST /api/v1/attendance/settings/edit-window-versions` | `schedule_edit.py:67 create` |
| `POST /api/v1/attendance/settings/edit-window-versions/{version_id}/action` | `schedule_edit.py:99 action` |
| `POST /api/v1/attendance/settings/overlap-versions` | `schedule_overlap.py:62 create` |
| `POST /api/v1/attendance/settings/overlap-versions/{version_id}/action` | `schedule_overlap.py:92 action` |
| `POST /api/v1/attendance/settings/period-warning-versions` | `schedule_period.py:78 create` |
| `POST /api/v1/attendance/settings/period-warning-versions/{version_id}/action` | `schedule_period.py:121 action` |
| `POST /api/v1/attendance/settings/weekly-warning-versions` | `schedule_week.py:64 create` |
| `POST /api/v1/attendance/settings/weekly-warning-versions/{version_id}/action` | `schedule_week.py:98 action` |

### 期间锁定、节假日和浏览器打卡导入：4 项

期间锁定及解锁还会调用 `attendance_closing_execution.confirm/reopen`，这些服务处理的是考勤依据和核定结果，不检查当前经办登录。节假日保存只有入口功能权限及输入事务锁。浏览器导入把已有范围交给 `persist_import`，该服务在来源锁后做保存，但没有 Request 或当前经办认证复核。

设备导入 `/api/v1/external/v1/attendance/import/punches` 另走 HMAC；不能为它新增假的 HR 登录要求。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/attendance/import/punches` | `attendance.py:155 import_punches` |
| `POST /api/v1/attendance/settings/period-locks` | `attendance_locks.py:74 create` |
| `POST /api/v1/attendance/settings/period-locks/{lock_id}/unlock` | `attendance_locks.py:125 unlock` |
| `POST /api/v1/attendance/holidays` | `attendance_schedule.py:331 upsert_holidays` |

### 计件和个税：4 项

计件录入、审核已有独立功能权限、金额显示权限、员工范围和工资可改检查；个税输入也会锁员工。但这四项未见当前经办 User 登录版本复核。录入人和审核人必须分开这一业务约束不等于审核人当前角色仍有效。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/payroll/tax/policies` | `payroll_tax.py:58 create_policy` |
| `POST /api/v1/payroll/tax/inputs` | `payroll_tax.py:85 create_input` |
| `POST /api/v1/payroll/piecework/batches` | `piecework.py:101 create_batch` |
| `POST /api/v1/payroll/piecework/versions/{version_id}/review` | `piecework.py:189 review_version` |

### 员工申请、审批及员工培训：7 项

`employee.py` 的七个保存函数没有接收 Request，也没有调用 `current_login` 的末端复核。审批动作的驳回、会签未完成、流程继续和最终完成分支分别提交，均需覆盖。请假额度、补卡、加班、公出完成服务锁定和核对的是 Applicant User；不能把这些锁当作审批人的登录复核。

本人新建、重提等也不能仅因 Applicant 等于当前 User 就免查：`leave_usage._owner` 只核申请人关联及员工状态，没有核本次会话的登录版本。员工自报培训和交卷在 `employee.py`，不在已经修复的培训管理保存函数内。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/my/requests` | `employee.py:274 create_request` |
| `POST /api/v1/my/todo/{node_id}/act` | `employee.py:542 act_on_todo` |
| `POST /api/v1/my/requests/{instance_id}/withdraw` | `employee.py:687 withdraw_request` |
| `POST /api/v1/my/requests/{instance_id}/urge` | `employee.py:734 urge_request` |
| `POST /api/v1/my/requests/{instance_id}/resubmit` | `employee.py:775 resubmit_request` |
| `POST /api/v1/my/training/catalog/{plan_id}/self-enroll` | `employee.py:1027 self_enroll` |
| `POST /api/v1/my/training/catalog/{plan_id}/exam/submit` | `employee.py:1169 submit_my_exam` |

## 账号角色管理：6 项部分保护，另行补验

六项统一经过 `rbac._lock_rbac_write`（111 行）：先取得全局事务锁 `1796040601`，再由 `_check_waiting_login`（121 行）读取当前账号的 active 状态及 `session_version`。这能拒绝在取得该事务锁之前已改密或被收权的旧版本，但未锁当前经办 User，也没有在这里复核 Redis 会话。后续对目标 Role/User 的行锁或 INSERT 等待，不能由前面的一次读版本自动覆盖。

`update_user` 有目标 User 行锁，但目标不一定是当前经办；即便恰为本人，版本读取发生在取得目标行锁之前，仍须按实际路径核对，不直接归为完整保护。

| 方法及完整路径 | 保存函数出处 |
| --- | --- |
| `POST /api/v1/rbac/roles` | `rbac.py:293 create_role` |
| `PATCH /api/v1/rbac/roles/{role_id}` | `rbac.py:338 update_role` |
| `POST /api/v1/rbac/roles/{role_id}/permissions` | `rbac.py:409 grant_role_permissions` |
| `POST /api/v1/rbac/users` | `rbac.py:548 create_user` |
| `PATCH /api/v1/rbac/users/{user_id}` | `rbac.py:587 update_user` |
| `POST /api/v1/rbac/users/match-employees` | `rbac.py:648 match_employee_accounts` |

保留现有 `test_role_configuration_race.py::test_waiting_role_write_rechecks_login_after_password_change`（49 行）：它真实等待的是全局事务锁，改密在版本检查之前完成，范围正确但有限。建议另外验证两种时序，不覆盖或替换旧用例：

1. 先让修改角色请求经过全局闸和版本检查，再真正等待目标 Role 行锁；在另一正常登录中修改当前经办口令后释放目标锁。检查旧表单是否拒绝，原角色是否保持。
2. 真正等待全局闸时，通过正常退出接口注销该请求所用的会话，再释放闸门。检查 Redis 会话失效是否也能拒绝；这与数据库版本变化分开记录。

这些仍是验证计划，不是已经复现的结果。若确认共有问题，应在六项共有的事务保护处统一处理，保留已有全局排队顺序及旧配置防覆盖检查，不逐接口重复堆叠认证代码。

## 已有经办登录保护的 9 项，保持原样

| 范围 | 当前保存保护出处 | 已有真实等待用例出处（本次仅阅读，未执行） |
| --- | --- | --- |
| 年度发放计划 1 项 | `annual_payments.py:121` 员工锁后 `current_login(lock=True)`，到 145 行提交 | `test_annual_payment_plans.py:163` |
| 离职待扣款核定 1 项 | `annual_balances.py:78` 员工锁后复核当前登录，到 110 行提交 | `test_annual_balances_api.py:152` |
| 年度收回登记、事件和重新核定 3 项 | `annual_recoveries.employee_for:45` 员工锁后锁当前 User 并复核登录；三个写入入口复用，到各自提交 | `test_annual_recoveries_api.py:215`、`test_annual_recheck_payroll.py:162` |
| 工资试算、锁定、调整 3 项 | `payroll.py:756/1117/1248` 在真实登录分支锁当前 User 并复核，贯穿后续保存 | `test_annual_recovery_payroll.py:239`、`test_payroll_adjustment_waiting_access.py:14`；不把一个锁定用例声称覆盖全部试算时序 |
| 本人修改口令 1 项 | `auth.py:231` 直接解包真实登录的 User，并锁行后改密、递增版本和提交 | `test_hs02_sessions.py:124` |

这九项只说明此处已找到当前经办的认证保护链，不是所有员工范围变化或所有后续等待的完整证明。不能因此替换其最终同版检查，也不在本轮给它们反序新增锁。既有真实测试和历史通过记录仍各归其原版本。

## 建议下一小批：归属方案、期间锁定及节假日

先做 5 个路由、6 个实际动作：归属保存、归属启用、归属暂停、期间锁定、期间解锁和节假日保存。它们共享考勤输入事务闸门，业务准备较少，可先核共同根因，再接其余具名版本。

准备使用 `accounts` 的真实数据库账号、独立普通管理角色及正常登录 Cookie；功能包含 `attendance:read/write/calculate`，人员范围明确为 company。借用既有 `test_day_policies.py`、`test_attendance_locks.py` 的业务参数结构，但不沿用 FakePrincipal；期间先用普通锁定，不带结账预览，再另验核定分支。所有员工、日期和名称使用独立合成资料，避开公司记录。

第一组每个动作各做正常对照、等待中收回功能、范围变为仅本人、停用经办账号，准备 24 项。必须通过数据库观察确认请求已实际等待，不能只暂停客户端或延迟提交。改角色会使旧会话版本失效；即便重新登录后该全局功能仍允许，旧会话这一次也应被拒绝。

等待时序分开记录：先占考勤输入闸，确保入口验证已完成后等待，再由另一真实管理员变更角色或账号；另外针对归属新增、锁定新增或事件新增，用精确目标表的维护事务锁阻住真正 INSERT，在保存等待后变更当前经办权限。普通业务闸等待和实际写表等待不得合并成一种证据。

每项检查返回结果及相应 Plan/Version/Event、Lock/Event 或 Holiday 记录；被拒绝时不能残留新行、半批节假日或改变核定考勤。原工资和税费也须保持。保留首轮失败及准备错误，修复后的结果另记；静态发现不提前填 FAIL 或 PASS。

共同保护如需修复，应先选清楚统一的管理保存边界，完成业务实际等待后再复核当前经办登录和完整范围，避免只补一个入口或只在取锁前检查。员工审批这类已有 Applicant User 锁的链路另做锁顺序设计，不能直接照搬本组末端加锁。

其余 37 项和 6 项仍按本表保留；下一小批完成后继续逐组验证，不据此宣称全 API、完整角色体系、最终服务器整合、Safari 或公司业务验收已经完成。项目原 47 项及 `H2-04 PARTIAL` 保持。
