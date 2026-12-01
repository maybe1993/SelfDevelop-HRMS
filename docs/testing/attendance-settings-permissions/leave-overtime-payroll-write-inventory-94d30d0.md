# 请假、加班与工资保存检查清单（94d30d0，只读）

本清单以根提交 `94d30d0` 为唯一代码来源，状态 `STATIC_REVIEW_ONLY`。只阅读代码、测试和已有交付说明，没有修改应用或原测试，没有运行本地/服务器检查，也没有新增反例。静态缺口仅作为下一批服务器验证候选，不能计作已确认漏洞。

## 本次范围和计数

核对34个实际会提交业务写入的函数：请假及额度8个；经典加班规则、核对版本、周期上限8个；`payroll.py`12个；薪资档案、年度计划、待扣核定及年度收回6个。同一函数内多个commit分支仍只计一个入口。

`leave_actions.py` 是错误转换/额度服务适配，实际请假HTTP路由在 `attendance_schedule.py`；经典加班规则也在该文件，没有独立 `leave.py` 或 `overtime_rules.py`。POST只读预览、公式校验不列入34个写入口。培训、保险、组织、人事生命周期、已检查的排班/重算/月报及审批管理不重复清点；员工自助审批、公出、计件、个税维护等仍属于其他专项，不能从本清单推导完整系统通过。

下面“无末端认证”表示入口之后没有再次调用当前登录检查，也没有找到贯穿保存的当前经办User锁；业务来源/员工/额度锁不能替代登录检查。“有User锁”表示主要业务等待后调用 `current_login(..., lock=True)`，持有经办User行至提交；不是说这个函数所有后续SQL都不会等待。

## 请假、假别及额度：8个

以下全部位于 `apps/api/app/api/attendance_schedule.py`。相关服务 `leave_usage.py`、`leave_reconciliation.py`、`attendance_freshness.py`、`exempt_execution.py` 均已沿调用链阅读；它们的业务保护没有收到当前Request，也未复核经办登录。`leave_usage._owner` 会锁申请人User，但HR代录、HR额度维护这些路径不调用它，不能把申请人保护算到经办权限上。

| 函数、源码行 | 入口功能及人员范围 | 当前保存前保护与最晚可能等待 | 当前覆盖及后续判断 |
| --- | --- | --- | --- |
| `create_leave`，430 | `leave:write`；入口`access.employee`核对目标员工 | `record_manual`取得考勤来源锁、目标Employee、已有额度行；有额度还锁假别、排班与班次及归属方案。写LeaveRecord/LeaveUsage后，`leave_changed`核对锁定期间并写AttendanceChange，最后commit。无末端认证/范围重建 | 代录额度占用/撤销已有业务测试；真实等待撤功能/缩范围仍待准备 |
| `update_leave_status`，499 | `leave:write`；入口`access.record(LeaveRecord)` | `lock_employee`等来源/Employee，refresh请假；恢复占用/释放额度后可能flush，`leave_changed`再写影响记录。无末端认证/范围重建 | 有审批来源不能恢复、手工来源可恢复等测试；不等于收权等待已覆盖 |
| `create_leave_type`，602 | `attendance:write`；全局目录，无员工范围校验 | `protect_catalog`先等来源，核对已启用豁免/期间；末尾INSERT还可能等key唯一/维护表锁。无末端认证 | 假别业务引用/豁免保护不能算经办收权检查 |
| `update_leave_type`，641 | `attendance:write`；全局目录 | 来源锁，启用目录改名额外`protect_catalog`；修改行在commit的UPDATE仍可能等待。无末端认证 | 代码校验编码冲突但不更改原key；不得为权限测试改变这一规则 |
| `delete_leave_type`，692 | `attendance:write`；全局目录 | 来源及目录保护；有请假引用则UPDATE停用，否则DELETE；两个分支各commit，均可在目标写入等待。无末端认证 | 需分别保留“有引用只停用”和“无引用可删”正常对照 |
| `confirm_quota_review`，846 | 同时`leave:write`、`leave:read`；入口`_review_quota`核对目标额度员工 | 服务`confirm`等来源/Employee，再refresh额度FOR UPDATE；算历史、幂等校验、写Review和额度flush；无末端认证/范围重建 | `test_quota_review`有权限、原账/失败回撤与并发额度检查；没有真实撤权等待 |
| `grant_leave_quotas`，861 | `leave:write`；循环前`require_ids`核对完整申报人员 | 按员工/假别顺序`set_grant`：来源、Employee、现有LeaveQuota FOR UPDATE，最终逐项flush，新增还可能等唯一/FK。无末端认证/范围重建 | 已有混入越界人员整批拒绝；未覆盖等待后收权及较晚批次等待 |
| `calculate_annual_quota`，883 | `leave:write`；选全体在职员工后`require_ids`完整核对，范围不足整批拒绝 | 逐员工/假别`set_grant`，同上；最后一份额度flush后commit。无末端认证/范围重建 | `test_annual_quota_all_targets_checked_before_update`只是进入写入前完整范围对照，不是等待期间收权 |

可复用的明确等待：考勤来源锁、已有额度行锁、目标员工锁、假别目标UPDATE/DELETE；HR代录正常资料必须有合法排班/假别/归属等，不伪造可信审批。目录新建名称/编码唯一等待与维护占表要另标场景。优先按业务锁准备，请假来源、额度明细和AttendanceChange全部快照，拒绝时不能只看HTTP状态。

## 加班：8个

| 文件/函数、源码行 | 功能/范围在哪里检查 | 最晚可能等待及保存前认证 | 当前覆盖与边界 |
| --- | --- | --- | --- |
| `attendance_schedule.py::create_overtime_rule`，1320 | `attendance:write`；全局规则，未调用人员授权范围过滤 | key存在性读取后INSERT，code唯一或维护表锁仍可等；无末端认证 | 不将申报的业务适用范围等同经办授权；后续应按现有规则准备 |
| 同文件`update_overtime_rule`，1345 | 同上 | 校验编码冲突、赋值及`_apply_ot_v2`后commit的UPDATE可等；无末端认证 | 参数分支应有实际变化，不能用无变化保存代替 |
| 同文件`disable_overtime_rule`，1376 | 同上 | status=disabled后commit的UPDATE可等；无末端认证 | 需要先启用的独立规则作为正常对照 |
| 同文件`enable_overtime_rule`，1390 | 同上 | disabled→active的UPDATE可等；已active分支无业务写入；无末端认证 | 必须用disabled，不能拿幂等返回当等待保护 |
| `rule_versions.py::create_version`，54 | `require_manager`：`attendance:write`且全公司范围 | 服务`save_version`先等advisory(20261101,24)，再锁OvertimeRule；校验来源及引用，INSERT版本/flush，commit。无末端认证/manager重建 | 来源版本冲突及并发同级仅一份保存已有业务测试；不等于撤权等待 |
| `rule_versions.py::execution`，96 | `require_manager`并须`attendance:calculate` | 来源锁→版本FOR UPDATE→范围/快照/锁定期间保护→INSERT启停事件/flush→commit；无末端认证/manager重建 | 启停状态/摘要/锁定工资保护已有业务测试；可用来源或版本真实行等待补验证 |
| `overtime_cap.py::create`，67 | 经`preview`→`require_manager`：维护且全公司范围 | 预览先等考勤来源，读源合规/周期、核对完整周期/人员，再写上限版本commit；INSERT仍可能等FK/唯一。无末端认证/manager重建 | 原请求上限算法与启用前预览已有测试；本函数不是纯预览，它会保存版本 |
| 同文件`action`，99 | `require_manager`：维护且全公司范围 | 来源锁后查版本及启停历史，启用时再核完整来源/冲突；写启停事件commit可能等FK。无末端认证/manager重建 | 同状态分支无写；必须明确发生enabled或stopped变化 |

`overtime_cap_preview.preview`只是读取；但上限`create`复用了它，入口检查发生在来源锁之前。`require_manager`只检查传入Principal和当前员工范围，没有当前登录版本复核，不能把它称作末端认证。

## 工资方案、工资与工资条：12个

以下全部位于 `apps/api/app/api/payroll.py`。管理写入除员工确认外，入口均要求对应功能及 `payroll:view_amount` 在工资上下文可见。

| 函数、源码行 | 功能/人员范围 | 最晚可能等待、登录复核位置 | 判断 |
| --- | --- | --- | --- |
| `publish_scheme`，212 | `payroll:write`；全局方案 | 读方案/薪资项并校验后UPDATE发布，在commit可等；无末端认证 | 已发布幂等无写分支不能代替正常发布 |
| `unpublish_scheme`，280 | `payroll:write`；全局方案 | 核对无锁定任务后UPDATE草稿，在commit可等；无末端认证 | 须保留已锁任务拒绝规则 |
| `create_scheme`，340 | `payroll:write`；全局方案 | 查(code,version)后INSERT，唯一/维护锁可等；无末端认证 | 静态待验证 |
| `create_salary_item`，375 | `payroll:write`；全局方案及本方案项 | 校验草稿、公式及同码后INSERT，可等方案FK/唯一；无末端认证 | 公式正常/引用错误是业务对照，不是收权证据 |
| `update_salary_item`，545 | 同上 | 先赋值，再查询兄弟项，ORM可能在该SELECT前autoflush等待目标UPDATE；commit也可能等；无末端认证 | 最晚等待不能只按commit定位，须覆盖实际autoflush |
| `delete_salary_item`，606 | 同上 | 草稿/引用校验后DELETE，commit可等；无末端认证 | 被引用拒绝与可删除正常必须分开 |
| `calculate`，648 | `payroll:calculate`；入口完整目标`require_ids`，业务锁后新建access再核完整目标 | 来源锁→工资key→Employee NO KEY UPDATE→current_login(User FOR UPDATE)→新范围；其后任务flush、工资upsert、明细替换、年度/税费处理仍有SQL等待，User锁贯穿commit | 已有真实等待功能收回；不重复造相同反例。真实Cookie的session_version为int；源码为兼容旧Principal保留条件分支，本批不改、不拿模拟主体作为真实认证证明 |
| `lock_task`，1063 | `payroll:lock`；入口`_accessible_task`核对全部人员，锁后新access再查整任务 | 来源锁→工资key→完整Employee锁→current_login(User FOR UPDATE)→重核范围，后续税台账/年度记录flush可等，User锁贯穿commit | 已有none/permission/display/scope真实等待4项；不是只有普通并发测试 |
| `create_adjustment`，1192 | `payroll:adjust`；入口工资记录范围，业务锁后新access+require_ids | Employee NO KEY UPDATE→PayrollDetail FOR UPDATE→current_login(User FOR UPDATE)→重核人员；新调整FK/工资状态UPDATE仍可能等，User锁贯穿commit | 功能/金额/范围真实等待4项，已有历史修复和服务器证据，不重复开发 |
| `issue_payslip`，1382 | `payroll:issue_payslip`；入口工资记录范围 | 查已锁状态/已发记录后INSERT PayslipIssue，FK/唯一或维护锁可等；无末端认证/范围重建 | 初始隐藏金额拒绝不等于在途保护 |
| `issue_task_payslips`，1433 | 同上；入口`_accessible_task`完整任务范围 | 逐人查已发并add，下一SELECT可autoflush前一个INSERT；末次commit也可等；无末端认证/范围重建 | 拒绝时应证明整批零新增，不能只看首人 |
| `acknowledge_payslip`，1614 | `portal:access`且会话关联本人；`issue.employee_id==principal.employee_id` | 已确认幂等无写；未确认UPDATE在commit可等；无末端认证/本人关联重新读取 | 自助确认没有要求管理金额显示，不新造该要求。后续若测账号解绑/失效须正常管理员接口 |

这些锁定登录的工资入口，不应机械改成“所有flush后再锁一次User”。管理员撤权/停用会更新同一User登录版本；当业务已持有该User锁，撤权事务应排队，业务与撤权按实际事务顺序完成。这与“撤权已完成，排队业务仍保存”不同。应分别测试User锁之前的正常业务等待和User锁之后的真实串行顺序，不能为让撤权先完成改锁序、释放保护或绕过身份。

## 薪资档案与年度款：6个

| 文件/函数、源码行 | 功能、金额及人员检查 | 当前保护、最晚可能等待 | 已有真正等待检查 |
| --- | --- | --- | --- |
| `hr.py::upsert_salary_profile`，948 | `salary:write`+金额；入口access.employee，锁后复用原access再查目标 | Employee NO KEY UPDATE→无条件current_login(User锁)→原access员工校验→来源token→新增档案commit可等FK/唯一，User锁贯穿 | 档案正常/撤功能2项；不是等待中金额/范围/调经办部门全部已覆盖 |
| `annual_payments.py::create`，104 | `salary:write`+金额；入口及锁后原access.employee | 同样Employee→User锁，之后年度计划/期初/历史token核对和INSERT；User锁贯穿 | 计划正常/撤功能2项；不扩称金额/范围在途已测 |
| `annual_balances.py::create`，74 | `payroll:adjust`+金额；锁后重新employee_access、查员工、refresh | Employee NO KEY UPDATE→User锁→新人员范围；原工资/核定token、实际归还凭据检查及INSERT，User锁贯穿 | 正常/功能/金额/范围4项 |
| `annual_recoveries.py::create`，80 | `payroll:adjust`+金额；经employee_for锁后新access/refresh | Employee→User锁→新范围；年度原工资、旧表单及登记INSERT，User锁贯穿 | registration×4种 |
| 同文件`create_event`，120 | 同上；row须来自本员工的books | 经employee_for后检收回、作废/归还、凭据；事件INSERT可等唯一/FK，User锁贯穿 | receipt×4种；取消分支不直接借receipt结果称覆盖 |
| 同文件`recheck`，165 | 同上；row须来自本员工的books | 经employee_for后检原款/历史/核定token及未锁月份，INSERT重核事件；User锁贯穿 | 重核正常/功能/金额/范围4项 |

档案和计划锁后虽然又查Employee，但它们复用了等待前构建的EmployeeAccess，而非重建经办的部门范围。这是另一种“经办正常调部门、角色配置不变”的待核对边界，不能拿角色收权会失效Cookie的结果直接替代，也不能据此认定已存在缓存漏洞。前批培训真实调经办部门4项通过只对应培训场景，不替代这两个函数。

## 已有测试的准确节点及证据层次

这些节点均取自94d30d0。下面只说明代码确实执行了什么；除明确注明的旧交付证据外，不声称本轮已运行或整合候选全部通过。多数组内观测使用pg_stat_activity的等待类型/SQL匹配，并非全部都以pg_blocking_pids精确绑定持有者；复用时要保留各自证据强度。

真正正常登录、真实等待后正常管理员改角色的既有节点：

- `test_payroll_adjustment_waiting_access.py::test_adjustment_waiting_rechecks_current_role[none|permission|display|scope]`：持有PayrollDetail行，看真实等待，改角色后放锁，201/401；调整数量、工资状态、原工资/税额保持。历史服务器两设置各4通过见 `docs/testing/salary-profiles/adjustment-access-r5/README.md`，仅该历史R5，不能代替当前整合。
- `test_salary_profile_waiting_access.py::test_waiting_salary_save_checks_current_access[False|True]`：Employee等待，功能撤回，正常200/拒401，档案条数核对。
- `test_annual_payment_plans.py::test_waiting_plan_save_rechecks_login[False|True]`：Employee等待，功能撤回，201/401，计划数量核对。
- `test_annual_payroll_api.py::test_real_waiting_calculate_checks_permission_after_employee_lock[False|True]`：Employee等待，功能撤回，200/401；该节点只有状态断言，不能称完整原工资/全部副作用快照。
- `test_annual_recovery_payroll.py::test_waiting_payroll_lock_respects_configured_role_revocation[none|permission|display|scope]`：Employee等待，正常管理员改角色，200/401，年度收回采用事件数量。该节点真实覆盖锁定收权；普通工资/税费全字段保持另由业务组合核对，不能把节点本身扩大成全部快照。
- `test_annual_balances_api.py::test_waiting_review_checks_permission_and_money_after_employee_lock[none|permission|display|scope]`：Employee等待，核定事件数量；旧版本两设置专项见 `docs/testing/salary-profiles/annual-balance-api/README.md`。
- `test_annual_recoveries_api.py::test_waiting_save_rechecks_current_role_login`：`registration`、`receipt`分别×none/permission/display/scope，Employee等待，保存数量；旧登记专项见 `docs/testing/salary-profiles/annual-recovery/README.md`。
- `test_annual_recheck_payroll.py::test_waiting_recheck_respects_latest_role[none|permission|display|scope]`：Employee等待，角色功能/金额/范围变化后201/401及重核事件数量；本次只读定位，不报告新的运行结果。

以下有价值，但不能充作等待时撤权证据：

- `test_payroll_transactions.py::test_same_task_parallel_lock_accumulates_once`、`test_different_tasks_same_employee_ledger_no_lost_update`、`test_failure_after_tax_write_rolls_back_entire_lock_then_retry`：真实数据库并发/失败回撤；使用业务阶段暂停第一请求以安排第二请求，不在中间撤功能/金额/范围。
- `test_quota_review.py::test_review_requires_write_permission_and_employee_scope`：明确模拟Principal的初始权限/范围；`test_review_and_new_reservation_cannot_overdraw`：并发额度一致性，没有角色撤回。
- `test_hs01_extension.py::test_extended_unauthorized_writes_are_atomic`、`test_annual_quota_all_targets_checked_before_update`：混入越界/初始范围拦截，不能代表写入等待结束后重新核对。
- `test_leave_record_actions.py::test_approved_source_cancel_requires_new_request_and_keeps_guard`、`test_manual_cancel_retains_restore_and_readonly_has_no_actions`：撤销业务口径和只读按钮/初始接口约束。
- `test_leave_usage.py::test_manual_entry_cannot_bypass_reservation_and_cancel_restores`、`test_approval_and_withdraw_race_has_one_winner`：额度/审批事务正确性，不是HR经办角色撤回。
- `test_rule_versions.py::test_permission_boundaries_and_missing_reference_no_fallback`、`test_concurrent_same_level_publication_only_one_commits`：入口角色/引用和版本并发，没有真实等待中改角色。
- `test_overtime_execution.py::test_execution_permissions_expected_state_and_snapshot_unchanged`：初始角色/版本保护；`test_overtime_cap.py::test_cap_independent_transactions_wait_and_do_not_overbook`是申请上限并发，`test_cap_source_change_invalidates_save_and_management_permissions`是来源/管理初始权限，均非维护入口等待收权。
- `test_payroll_field_visibility.py::test_hidden_amounts_cannot_modify_calculate_lock_adjust_issue_or_salary_profile`：隐藏金额在请求开始前拒绝，不替代在途收金额。

## 后续验证建议与不能越过的边界

1. 先补请假8入口及加班8入口：采用已有合法业务来源，优先来源锁、已有目标行和额度锁，各有真实正常变化对照，再正常管理员撤功能；涉及明确员工范围或全公司manager约束的再加缩范围。无真实等待就标未覆盖，不能靠sleep/身份mock凑反例。
2. 工资方案6入口、工资条发放2入口及本人确认1入口为另一批候选，归工资维护协调，先真实来源/FK/目标行等待；工资条批发要核对整批资料。没有完整合法工资/税费来源，不用直接ORM“已锁工资”冒充真实工资验收。
3. 已有User锁保护的9个入口不重复做相同功能撤回用例；若以后补测，优先证明锁后串行、尚未覆盖的经办部门变化、资金/工资原记录完整保持。取得User锁之后再占新业务锁的顺序风险要单独读实际链，不能盲目套统一收尾helper。
4. RBAC是特殊例子：`rbac._lock_rbac_write`先取事务advisory再校验登录版本，角色修改会在事务内主动使包括自己的旧登录失效；若自改角色后机械调用current_login，会把合法修改自我判无效。该模块不在本34项里，也不在本轮提出统一改造。

本清单只保存审查结果，等待主任务按服务器证据安排下一批；没有追加业务配置、权限口径、应用补丁或测试运行。原资料、失败记录、已提交检查及正在运行的服务器来源全部保留。
