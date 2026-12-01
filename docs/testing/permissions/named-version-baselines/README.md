# 其余具名版本的真实登录等待准备

本批接在 `1d7772b308208a367df84c62d771aabfa153d8aa` 的真实账号基础上，应用仍为 `ae16fe153428ad90834746a7e11593b09f09690e` 的生产内容。只新增测试及中文说明，不改应用、旧测试或私有身份工具；本地及服务器均未执行。

## 公出、豁免及合并出勤：10 个入口，20 项准备

`test_public_named_versions_waiting_access.py` 每个入口各有正常保存、实际等待中收回功能两个对照：

| 保存内容 | 完整入口 |
| --- | --- |
| 公出核对版本 | `POST /api/v1/attendance/public-outing-rule-versions` |
| 豁免核对版本 | `POST /api/v1/attendance/exempt-review-versions` |
| 外出方案保存、启用 | `POST /api/v1/attendance/outing-execution`、`POST /api/v1/attendance/outing-execution/{version_id}/actions` |
| 出差方案保存、启用 | `POST /api/v1/attendance/trip-execution`、`POST /api/v1/attendance/trip-execution/{version_id}/actions` |
| 豁免方案保存、启用 | `POST /api/v1/attendance/exempt-execution`、`POST /api/v1/attendance/exempt-execution/{version_id}/actions` |
| 外出与出差合并出勤方案保存、启用 | `POST /api/v1/attendance/public-attendance`、`POST /api/v1/attendance/public-attendance/{version_id}/actions` |

动作入口首批明确选 `enabled`，包含其完整来源预览；不据此声称覆盖 `stopped`、接替旧方案或重复操作分支。

## 来源和身份准备

沿用真实 `accounts → payroll_transactions → day_period_writer`，保留已锁定工资、非空个税、另一位员工锁定后的手工 137 分钟出勤等保护样本。普通经办通过正常角色配置、员工绑定及登录取得真实 Cookie，不替代 `get_current_principal`。

`named_version_writer` 再通过正常接口新增独立部门和员工，为其安排目标日及相邻日期的八小时班，正常导入上下班卡并重算，确认实际日报为 480 分钟且不缺卡。测试用的规则、核对版本、归属版本和启用事件全部通过正常接口生成。

外出和出差规则选不需打卡、不计休息日，明确绑定新员工和一天日期；豁免核对明确选择豁免打卡及当时启用的全部假别。归属分别为外出、出差或豁免的排班日，先正常启用，再进行正常只读预览。公出预览要求 `ready`，豁免预览要求完整且为 480 分钟。

合并出勤同时绑定外出与出差两种配置；本批没有新增公出或请假申请，没有直接制造可信审批记录。它检查的是没有申请时也可保存、启用的有效配置和权限边界，不是公出分钟、请假额度或工资对账验收。已有审批及生效记录一并只读比较，保持原样。

## 两种实际业务等待分开记录

- 公出核对版本保存直接锁来源 `OutingRule`，没有共用输入闸。因此持有明确来源行的 `FOR UPDATE`，按 holder PID 观察该请求实际等待，并核对其 SQL 指向来源表及 `FOR UPDATE`。标为 `source_row_for_update`。
- 其余九个入口在业务链中使用考勤输入事务闸；通过独立连接占闸，核对相同 advisory 锁一方持有、一方未授予，标为 `attendance_input_advisory`。

管理员正常收回功能后，再次确认原请求仍在该等待位置，随后释放锁。不能用入口前改角色、客户端暂停或固定延时替代。业务来源行锁和输入闸都不是数据库维护事务占表，本批不声称覆盖维护 INSERT 等待。

正常保存只允许新增本次确定的版本或事件，核对员工、日期、来源、摘要、经办和动作；旧行及其余业务资料必须保持。撤权要求旧 Cookie 返回 401，全部业务资料保持。日志只输出固定 proof 名、动作、等待分类、状态和保持性布尔值；不打印工资、Cookie 或 SQL 全文。

共享准备及观察在 `tests/named_version_waiting_helpers.py`。清理顺序为本批执行事件和方案、核对版本、归属事件和版本、原规则，再清理本批新员工及其导入资料；原工资夹具最后清理自己的合成资料，不动其他资料。

## 状态与执行边界

当前这 20 项只完成静态准备，运行结果均为 `unknown`，由主负责人统一安排服务器。来源摘要或有效排班预览未通过时应保留准备错误和原因，不制造可信来源或放宽断言。首次失败、修复重验和最终同版结果分别保存。

后续排班限制与预警十个入口另存一组；本批不替代其余权限、最终完整检查、Safari 或公司业务验收。原 47 项及 `H2-04 PARTIAL` 保持。
