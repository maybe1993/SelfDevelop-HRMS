# 账号与员工入口的权限证据

核对日期 2026-12-11。候选工作树读取到 `3c19e509`。范围为 `94ed92bc` 至 `fba37dfe` 增量中 `auth.py`、`rbac.py`、`employee.py` 的 5 个入口。上述 3 份路由文件和相应 3 份后台测试在 `fba37dfe` 与 `3c19e509` 字节一致。本次只读核对代码及归档。 [入口清单](route-delta-fba37dfe.json)

## 逐入口核对

| 入口 | 已有服务器证据 | 仍待核对 |
| --- | --- | --- |
| `GET /api/v1/auth/password-policy` | `35fb7e9d` 首组后台完整执行的汇总与在该版实际收集范围内的测试源码对应。普通已登录账号读取默认规则，再次登录后读到管理员保存的新规则。未登录返回 401。此处读取的是全公司生效规则，返回启用状态、最小长度、字符种类数和版本，适用于已登录的普通账号。 | 专门标记为只读的角色及首次登录待改密账号直接读取该入口未见逐项运行回执。后端允许待改密状态读取，已有改密办理样本也未对该 GET 单独断言。 |
| `GET /api/v1/rbac/password-policy` | `35fb7e9d` 同一后台汇总对应的断言中，无 `system:rbac` 的普通账号返回 403，管理员读取 200。另一次管理员登录读到已保存的配置，并用独立数据库会话核对规则和版本。 | 专门的只读角色，以及仅授予 `system:rbac` 的普通系统管理员直接读取此 GET 的单独运行回执待补。普通系统管理员保存时收到规则响应以及普通登录读取生效规则分别属于其他入口。 |
| `PUT /api/v1/rbac/password-policy` | `35fb7e9d` 同一后台汇总对应的断言中，无 `system:rbac` 的普通账号保存得到 403，随后由原有独立管理员登录读回原配置。授权普通系统管理员可启用和关闭，管理员独立读回关闭状态。管理员成功保存有重新登录和独立数据库行核对。两管理员同时保存分别得到 200、409，第三次独立登录读回唯一生效规则。 | 专门的只读账号保存被拒后，逐项核对独立数据库中的规则和版本，以及同一最终候选的逐例回执待补。已有 403 检查在下一步正式保存前经独立管理员读取默认配置，同一步未直接检查数据库。 |
| `GET /api/v1/my/attendance/calendar` | `cfdb4d3a` 两种服务器设置各 23 项、`814662dc` 各 43 项，均明确列出本入口的测试文件。用普通账号正常登录并核对非超级管理员身份。仅有 `portal:access` 的员工看见本人有效打卡、已批准请假和加班，数据包含跨月、闰日和撤销边界。另有仅 `attendance:read` 的普通账号实得 403。看本人和拒绝来自不同登录，测试用独立数据库会话预置两名员工的已批准与撤销资料。 | 拒绝后未再以新的本人登录或独立数据库会话复核原考勤资料。未关联员工的账号、本次候选同版回执和实际 Safari 办理记录待补。 |
| `GET /api/v1/my/makeup-time-options` | `26c6293e` 两种服务器设置各 132 项，明确列出测试文件。实调后台路由，在隔离数据库的本人关联及纽约时区资料下取得 200 和两个重复时点。夹具通过正常登录取得 Cookie，同时为该路由注入测试专用的身份和数据库会话，身份带超级管理员标记。该用例证明后台能按配置计算，普通员工权限仍待确认。后续审批生成打卡有数据断言，属于另一项写业务。 | 仅有 `portal:access` 的普通员工、只读考勤账号、未关联员工以及两名员工各自使用本人历史时区的普通登录对照未见该入口的服务器回执。现有测试未在 GET 前后通过独立登录或独立数据库会话核对打卡、申请或待办。 |

## 回执及证据边界

- **密码规则。** `35fb7e9d` 的全量后台第一种设置汇总为 4,319 项通过、1 项失败，归档唯一失败为登录来源检查，第二种设置和全量网页未执行。该冻结版含 `test_company_password_rules.py`，与本次候选字节一致。整套运行脚本包含该测试，范围判断来自汇总与冻结断言对照，归档未提供三个入口的逐例原始回执。`0091→0100` 副本升级覆盖新表迁移。旧 `0073` Safari 有合成员工改密记录，新规则的管理与用户读取仍待实际办理。密码规则网页测试源码以模拟响应检查界面和调用。 [历史完整后台回执](../server-candidate-check/full-result-35fb7e9d.json) · [全量运行脚本](../../../infra/scripts/run-tests.sh#L84) · [权限与独立回读断言](../../../apps/api/tests/test_company_password_rules.py#L81) · [普通系统管理员及冲突回读](../../../apps/api/tests/test_company_password_rules.py#L173) · [副本升级](../server-candidate-check/0091-to-0100/migration-verification.json) · [旧改密实操](../auth-sessions/sec02-safari-0073.json) · [密码规则网页测试](../../../apps/web/src/test/password-policy.test.tsx#L19)
- **员工考勤月历。** 两份后台专项明确列出测试。较新的 `814662dc` 与当前候选月历路由函数、月历测试字节一致。网页 `97ee60f3` 归档的月历 3 项使用模拟数据覆盖显示和失败重试。 [月历服务器专项](../employee-attendance-calendar/api.json) · [后续服务器回执](../group-timezones/payroll-and-portal-814662dc.json) · [本人和仅考勤查看角色断言](../../../apps/api/tests/test_employee_attendance_calendar.py#L14) · [普通角色登录](../../../apps/api/tests/test_insurance_piecework_visibility.py#L13) · [月历网页回执](../group-timezones/calendar-and-detail-97ee60f3.json)
- **补卡时间选项。** `26c6293e` 与当前候选的员工路由文件和该测试字节一致。网页 `462ea2ba` 专项 8 项覆盖选项显示和表单，模拟了接口响应。两个员工 GET 均经 `_require_employee` 读取当前登录关联，并要求 `portal:access`。 [补卡服务器回执](../group-timezones/makeup-time-26c6293e.json) · [时间选项断言](../../../apps/api/tests/test_makeup_completion.py#L343) · [审批夹具](../../../apps/api/tests/test_approval_completion.py#L19) · [员工自助共同前置](../../../apps/api/app/api/employee.py#L136) · [补卡网页回执](../group-timezones/makeup-resubmit-web-462ea2ba.json)
- **同版状态。** 已归档的 `fba37dfe` 两组各 18 项后台专项只运行年度工资文件。上述 5 个入口仍待同一冻结候选、普通角色、只读角色和必要独立回读的完整收证。 [同版年度工资专项](../group-timezones/distinct-annual-attendance-fba37dfe.json)
