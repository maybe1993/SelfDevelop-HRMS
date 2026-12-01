# 浏览器打卡导入的排队权限检查准备

状态：`PREPARED`。本批只新增测试和本说明，没有改应用、共用导入函数或外部设备接口，没有运行本地或服务器测试，不预判新的漏洞。

基座：`931c85a1e3b5b6d0f30d4851327c80ddfba647e2`。分支 `codex/browser-import-wait-baseline-20261201`。

## 一个入口、五项

仅检查 HR 浏览器入口 `POST /api/v1/attendance/import/punches`。

| 后缀 | 真实考勤输入闸等待期间的操作 | 释放后的预期 |
| --- | --- | --- |
| `none` | 保留当前权限和登录 | 200；一个批次、两名员工共四张卡全部成功 |
| `permission` | 管理员正常撤掉 `attendance:import`，保留查看权限 | 401；整批不保存 |
| `scope` | 管理员正常把范围从全公司改为仅本人 | 401；整批不保存，不仅保存本人的部分 |
| `disabled` | 管理员正常停用经办账号 | 401；整批不保存 |
| `logout` | 经办正常退出当前登录 | 401；整批不保存，数据库登录版本保持 |

新文件 `apps/api/tests/test_browser_punch_import_waiting_access.py`，函数 `test_browser_import_rechecks_access_after_real_source_wait`，五个明确参数样本。正常结果、准备失败、权限反例和日志收集状态分别记录；未执行前不填通过。

## 经办权限及输入资料

复用 `day_period_writer` 中已通过正常试算及锁定形成的工资税费、另一位被锁定员工的手工考勤。该准备原本使用考勤维护和计算权限；本批另建 `browser_import_writer`，在准备完成后由正常管理员接口把经办角色改成**仅** `attendance:read`、`attendance:import`，范围为全公司，再正常重新登录。

检查 `/auth/me` 中经办不是超级管理员，关联实际员工、范围和两项权限均准确，没有 `attendance:write`、`attendance:calculate` 或测试认证标记；没有替换身份函数。这里绑定员工也让批次的实际提交人可核对。

每批只含经办所关联员工和新建另一位普通员工，2026年12月15日各一张09:00上班卡、一张18:00下班卡。另一位保留手工考勤的锁定员工不在输入中。来源和批次均是本次独有，来源不使用设备专用配置或 `makeup_approval`，没有未知员工、重复编号或错误映射来干扰权限结果。

## 等待位置已静态定位

浏览器入口先检查 `attendance:import`，建立当前 `EmployeeAccess`，再进入 `persist_import`。共用保存函数先取 `lock_sources` 的 `hrms-attendance-inputs` 事务锁，再按来源取另一把事务锁，随后读员工、原记录和批次，新增批次及卡片，并在函数内提交。

本批只在独立连接真实持有前一把考勤输入事务锁。复用原 `observe_day_period_source_wait`，从 `pg_stat_activity`、`pg_blocking_pids` 和 `pg_locks` 核对指定连接与请求锁确实对应，等待类型是 `advisory`，等待 SQL 包含 `hrms-attendance-inputs`。不使用客户端暂停、修改业务函数、账号行锁或维护占表来代替。

等待中通过正常 `patch_role`、`patch_user` 或 `/auth/logout` 完成对应操作，30秒内无法完成算准备限制。原 Cookie 在另一个客户端回读 `/auth/me`：正常对照应200，其他应401，并确认原 Redis 登录记录已失效。角色撤权、缩范围和停用应令数据库登录版本增加一次，退出则保持；权限和范围还从正常操作后的数据库资料核对。

确认原导入仍处于指定等待后才释放锁。授权操作后的账号和角色全字段快照另存，原保存不能再次改变它们；正常等待和退出均不应改变数据库账号角色资料。

## 原资料保护及清理

保护快照包括原归属、期间锁定、节假日、打卡、排班、考勤、月报、薪资、社保、工资任务与明细、调整、个税政策及期初资料、税账；额外加入所有导入批次。明确检查旧工资任务为 `locked`，旧个税累计收入及税款为正；另一位锁定员工仍有137分钟出勤、9分钟迟到的手工结果。

正常对照只允许新增一个浏览器批次和四张准确的卡：来源、员工、日期、分钟、类型、批次关联、内容摘要和提交人逐字段核对，`authenticated_device` 必须为 `False`。旧行和其他表全部保持，再由正常批次查询接口回读四行成功。

四项失效场景要求整批拒绝并且全部业务资料保持，不能出现一部分员工已保存或只留下批次的情况。公开证明行 `BROWSER_PUNCH_IMPORT_SOURCE_WAIT` 仅输出状态码、变化表名、真假值及连接编号，不输出 Cookie、账号口令摘要或工资金额。

清理只按本次独有来源和四个记录编号删除新增卡片，按本次来源和批次号删除批次，再删本次新建的第二名导入员工；原上层准备照原方式清理本次工资及锁定合成资料。没有清表或覆盖旧资料。

## 外部设备接口保持独立

不调用、不修改 `POST /api/v1/external/v1/attendance/import/punches`、`verify_external` 或任何 HMAC 测试，不给设备分支新增 HR Cookie 要求。本批只有浏览器角色登录检查，不能当作设备签名、防重放或设备来源验收。

| 未改的依赖与应用 | SHA-256 |
| --- | --- |
| `apps/api/tests/test_day_period_waiting_access.py` | `2162efcfaec4a07f7b1a796a8b345a4a676c2367533c4c32577b15831e022226` |
| `apps/api/tests/test_payroll_transactions.py` | `12ec06a56d69e1075bdd6bec7e5b1b02dfbcf94191e64e2e529d4868c1bb5256` |
| `apps/api/tests/test_hs02_sessions.py` | `84e9b27f05556cd59f4465323db4a0977a26a56b2fa64c63eb5d435a2594680c` |
| `apps/api/tests/test_attendance_import.py` | `2af7cf5bb8a158b79fd0d81ef8ab06e1f155cc86a23ac8639dfdf8c4b951f087` |
| `apps/api/app/api/attendance.py` | `63c546e897b8ae1e902a0b0552c92e96edfa75f2279fa9545209aa76d2cbef2a` |
| `apps/api/app/services/punch_import.py` | `c777c5517261d68a788037d05540c4dd78bb68b60e794d026329c16da3b5f0fb` |
| `apps/api/app/services/external_import_auth.py` | `9b7cd81f98ec9784fc818e3a6e9f32034d609a1678b466c4d37392b701e0612d` |

本地只做文本、语法树、依赖路径和原件一致性检查，没有导入应用或执行测试。后续由主负责人统一在服务器冻结来源后执行，实际镜像、原日志、退出状态和结果另存；本批没有服务器通过、Safari、完整检查或发布结论。
