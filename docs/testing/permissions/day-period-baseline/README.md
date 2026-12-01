# 归属方案、期间锁定及节假日的真实等待基线准备

本批以 `ae16fe153428ad90834746a7e11593b09f09690e` 为基础，只新增测试及说明，不修改应用、旧测试或共用测试工具。本地只作静态核对，未构建、未连接数据库、未运行任何测试；也未安排服务器作业。以下是准备范围，不是实际结果。

## 两组分别记录

| 文件 | 准备项数 | 等待位置 |
| --- | ---: | --- |
| `test_day_period_waiting_access.py` | 24 | 考勤输入的正常业务事务闸 |
| `test_day_period_maintenance_waiting_access.py` | 2 | 归属版本表被维护事务占用，真正 INSERT 尚未完成 |

第一组有 6 个动作，每个动作分别做正常对照、收回功能、改成仅本人范围、停用经办账号：

- `POST /api/v1/attendance/settings/day-policies`：保存归属方案。
- `POST /api/v1/attendance/settings/day-policies/{version_id}/enabled`：启用归属方案。
- `POST /api/v1/attendance/settings/day-policies/{version_id}/stopped`：暂停归属方案。
- `POST /api/v1/attendance/settings/period-locks`：锁定指定员工日期。
- `POST /api/v1/attendance/settings/period-locks/{lock_id}/unlock`：填写原因解锁。
- `POST /api/v1/attendance/holidays`：一批保存两条节假日及调休资料。

这对应 5 个路由；归属启用、暂停共用同一路由模板。普通锁定不带结账核对参数，本轮不把它称作缺卡核定分支的覆盖。

第二组只选归属保存，另做正常与撤功能两项。固定维护锁为 `LOCK TABLE "attendance_day_version" IN SHARE MODE`；不接受任意表名输入，也不和第一组混作同一种等待证据。

## 真实账号和受保护样本

沿用 `accounts → payroll_transactions` 的真实数据库账号和普通角色。管理员通过正常接口绑定员工、设置 `attendance:read/write/calculate` 及 company 范围，再正常登录取得 Cookie；明确确认不是超级管理员、没有替代 `get_current_principal`，没有安装私有测试标记。

工资由既有正常试算形成，再通过正常接口锁定一份工资，确认实际有非空且金额大于零的累计工资和个税资料。另建一位合成员工，保留手工核对的出勤 137 分钟、迟到 9 分钟及备注，再通过正常接口锁定其日期。本批操作另一月份，不改这些记录。

保存前后逐字段比较 25 类记录，包含上述旧工资、税费、缴费、排班、打卡、日报、归属及期间历史。正常用例只允许新增本次确定的版本、事件、锁定或两条节假日；旧行必须保持。被收权或停账号的用例要求返回 401，全部业务记录保持。角色或账号变化本身单独通过正常接口完成，不放入“业务资料不变”的比较范围。

节假日选择数据库中尚未存在、也不在既有锁定日期附近的两天，不覆盖旧节假日。清理只针对本夹具的独立名称、员工和选定空日期；最后由原工资夹具清理其合成资料，不删其他员工资料。

## 怎样证明请求确实在等待

业务闸组通过独立连接持有 `hrms-attendance-inputs` 的事务锁，观察当前数据库中请求被指定 holder PID 阻塞；进一步核对 `pg_locks` 中同一个 advisory 锁确实一方持有、一方等待，等待 SQL 对应考勤输入闸。管理员完成变更后再次确认原请求仍在同一等待位置，再释放锁。

维护事务组进一步要求观察 `attendance_day_version` 的持有方 `ShareLock`、请求方未授予的 `RowExclusiveLock`，及该请求当前实际执行的 `INSERT INTO`。归属 Plan 已在同一事务中建立、Version 仍等待时撤权，失败后 Plan 也必须随整笔回滚，不能留下半份方案。

两组都不靠客户端暂停、sleep 延迟或提交前改角色来代替数据库等待。撤权若无法在持锁期间完成，单列为准备限制，不直接归因于权限问题；无论准备或断言怎样结束，先释放持锁连接，再收齐或取消未结束的请求，最后清理资料。

## 证据与后续执行

服务器运行时只额外打印固定 proof 名、动作、变更类型、等待类别、HTTP 状态、变化表名及保持性布尔值，不打印口令、Cookie、SQL全文或工资金额。

- 业务闸标记：`DAY_PERIOD_HOLIDAY_SOURCE_WAIT`，`stage=attendance_input_advisory`。
- 维护占表标记：`DAY_VERSION_MAINTENANCE_INSERT_WAIT`，`stage=database_maintenance_table_share`。

正常状态为保存 201 或操作 200；旧登录失效应为 401。首次业务结果、准备错误和之后修复重验分别保存，不将预期结果写成已经通过。两组均待主负责人在服务器隔离库统一执行，不替代其余具名版本、员工审批、最终完整检查或 Safari。

静态准备、来源指纹及旧文件保持情况见 `static-preparation-20261201.json`。项目原 47 项及 `H2-04 PARTIAL` 保持。
