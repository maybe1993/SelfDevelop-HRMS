# 0114 新增入口角色检查

本文保留修复前的用例缺口。[后续修复和服务器实测结果](payroll-relock-and-scope-20261212.md)另行更新。

核对范围为 `46cd9d3c` 冻结版相对 `2032d8e1` 新增的 15 个方法和路径。服务器入口盘点为 452 个，已在服务器核对。本次以 `git show` 读取源码和测试，并核对交付工作区的服务器回执。项目进度记录显示 `combined-46cd9d3c-r1` 已启动，所查文档未收录本版终态。以下 HTTP 状态均为现有测试的断言，服务器实测只在末节按原受测版本记录。[当前交付进度](../../progress/web-delivery-open-items-2026-12-04.md)

表内“无权”指缺少办理权限，“金额隐藏”指有办理权限但没有完整金额可见性。写入口分别记录权限拒绝、业务拒绝和独立回读。读入口的“无保存”表示无需验证保存结果，仍需验证返回内容。文件行号对应冻结版。

## 病假工资 6 个入口

前五项路径以 `/api/v1/payroll/sick-leave` 开头，第六项以 `/api/v1/payroll` 开头。地区及比例规则要求 `payroll:read`、`payroll:sick_leave_rule_manage` 及全公司范围。员工核定及工资明细的病假复核要求 `payroll:read`、`payroll:sick_leave_assess`、员工范围和完整金额可见性。地区和规则的响应只含地区信息和规则比例等资料，无员工金额可见性门槛。

| 入口 | 正常 | 无权 | 金额隐藏 | 部门越界 | 被拒绝后独立回读 |
| --- | --- | --- | --- | --- | --- |
| GET `/regions` | 全公司普通角色新登录读到新增地区，200。M1 | 缺单项授权的 HTTP 用例未见。 | 无员工金额门槛。M1 在空金额字段配置下正常。 | 有规则权但只有部门范围，403。M1 | 无保存。 |
| GET `/rules` | 全公司普通角色先读空列表，保存后新登录读到两版及正确分页，200。M1 | 缺单项授权的 HTTP 用例未见。 | 无员工金额门槛。M1 在空金额字段配置下正常。 | 该方法未见直接拒绝用例。 | 无保存。 |
| POST `/rules` | 全公司普通角色两次合法保存，201，检查版本、操作人和比例。M1 | 缺单项授权的 HTTP 用例未见。 | 无员工金额门槛。M1 在空金额字段配置下正常。 | 有规则权但只有部门范围，403。M1 | 403 后重新登录读取列表为空。一次重复请求 409 后，独立新会话在下一次成功保存后只读到两版。M1 |
| GET `/employees/{employee_id}/assessments` | 部门薪资专员读本部门员工的版本；另一次普通会话核对金额和两版历史，200。M2 | 仅有 `payroll:read` 且金额可见，403。M2 | 有核定授权但金额配置为空，403。M2 | 部门薪资专员查其他部门员工，404。M2 | 无保存。 |
| POST `/employees/{employee_id}/assessments` | 部门薪资专员两次合法核定，201，核对金额、操作人和版本。M2 | 已登录时取消核定权限，旧会话提交 401 或 403；等待保存时取消核定权限也有独立用例。M2、M3 | 空金额配置提交 403；等待保存时取消金额可见性，401 或 403。M2、M3 | 部门薪资专员保存其他部门员工，404。M2 | M2 中已有管理员会话分别读回其他部门无写入、撤权后历史未变。同角色新登录读到两版历史。M3 中管理员拒绝后新登录，核对无新增。 |
| POST `/details/{detail_id}/sick-leave-review` | 同部门普通薪资专员保存，201，同部门另一位只读账号可复查。S1、S2 | 仅有 `payroll:read`，403。S1 | 有核定授权但金额不可见，403；另两个既有 GET 返回 200 并省略 `sick_leave`。S1 | 外部门同权角色保存，404；既有明细及批次 GET 也为 404。S2 | S1 新登录的管理员读回未新增，库状态保持。S2 另一普通账号独立登录读回原版本、已计金额、依据编号和工资项，库状态保持。S3 中已锁 409 后由新登录管理员核对原工资、个税和复核版本。 |

- M1、M2、M3 分别为 `apps/api/tests/test_sick_leave_pay_management.py:23` 的 `test_region_rule_needs_company_scope_and_same_day_changes_keep_versions`，`:78` 的 `test_employee_assessment_requires_amount_permission_and_respects_department`，`:130` 的 `test_waiting_assessment_rechecks_current_role_before_creating_a_version`。对应实现见 `apps/api/app/api/sick_leave_pay.py:64`、`:110`、`:121`、`:133`、`:151`、`:163`。
- S1 为 `apps/api/tests/test_sick_leave_payroll_flow.py:442` 的 `test_only_sick_leave_assessor_with_full_amount_permission_can_save`。S2 为 `apps/api/tests/test_sick_leave_payroll_role_scope.py:102` 的 `test_department_assessor_saves_and_outside_role_cannot_read_or_change_review`。S3 为 `apps/api/tests/test_sick_leave_payroll_flow.py:330` 的 `test_approved_half_day_only_adds_or_deducts_reviewed_difference_and_locks_once`，拒绝与回读断言在 `:390–403`。对应实现见 `apps/api/app/api/payroll.py:1591`。

## 工资重开 9 个入口

路径以 `/api/v1/payroll/tasks/{task_id}/reopen` 开头。`/employees`、`/preview`、登记和取消依赖 `payroll:reopen`、`payroll:read`、完整金额可见性及员工范围。`/trial`、`/trial/save`、`/trial/saved` 另需 `payroll:calculate`，两个 `/trial/lock` 进一步要求 `payroll:lock`。这些是冻结版代码条件。下表单独记录已有角色断言。

| 入口 | 正常 | 无权 | 金额隐藏 | 部门越界 | 被拒绝后独立回读 |
| --- | --- | --- | --- | --- | --- |
| GET `/employees` | 部门普通角色只看到本部门人员、总数 1，第二页为空，200。R1 | 仅有工资查看权，403；有重开但缺工资查看权的直接 HTTP 用例未见。 | 有重开权但金额配置为空，403。R1 | 混合批次只列本部门人员，响应总数也按范围计算。R1 | 无保存。 |
| POST `/preview` | 部门普通角色预览本部门员工，200；管理员可区分单人是否已开始下月试算。R1、R2 | 仅有工资查看权，403；缺工资查看权已有服务层 E2，直接 HTTP 用例未见。 | 有重开权但金额配置为空，403。R1 | R1 普通角色混选两部门，只返回本部门员工。仅选其他部门返回空以及不查越界人员下月情况见服务层 E1，直接 HTTP 用例未见。 | 无保存。新登录角色用此入口核对取消结果。0114 新增的 `previous_locks` 有 L1 管理员正例，未见锁后普通角色对历史回执的边界专项。 |
| POST `/revisions` | 部门普通角色登记并重提，201；同请求重复提交回同一档。R1 | 仅有工资查看权，403；有重开但缺工资查看权的直接 HTTP 用例未见。 | 有重开权但金额配置为空，403。R1 | 提交其他部门的实际员工，404。R1 | R1 在多次拒绝后核对范围内修订条数、原工资项、个税、银行资料及员工新登录读回原工资条；越界目标的修订未见单独即刻回读。R2 的下月已开始业务拒绝由独立数据库连接查无修订且原记录一致。 |
| POST `/revisions/{revision_id}/cancel` | 部门普通角色取消、同次重试，200，核对原因、操作人和时间。R1 | 缺办理授权的直接 HTTP 用例未见。 | 未见。 | 本部门角色传入实际外部门员工，404；此案提交的修订 ID 属本部门，未见外部门已登记修订的直接用例。R1 | R1 在越界请求后先成功取消，再由新登录读回取消历史；拒绝后未在成功前独立读取待办。原工资及个税快照和员工新登录工资条保持。 |
| POST `/revisions/{revision_id}/trial` | 普通角色成功试算，200；L1 的有锁定权限的薪资专员也先试算。 | 缺 `payroll:calculate`，403。缺工资查看或重开权的直接用例未见。T1 | 有试算及重开权但金额配置为空，403。T1 | 管理员传入错误员工 ID 是 404，未见有权部门角色对实际外部门员工的直接试算用例。T1 | T1 在拒绝后由普通有权角色试算，另一个已登录的管理员试算并查数据库原工资与个税保持；无独立的拒绝后修订或试算草稿快照。 |
| POST `/revisions/{revision_id}/trial/save` | T2 管理员保存三版并可按同一请求重试，201；L1 的非管理员在锁定前实际保存，201。 | 缺授权的直接用例未见。 | 未见。 | 未见。 | T2、T3 验证依据变化拒绝 409 后草稿仍为空，分别用同一管理员会话或第二个已有管理员会话。原工资和个税有数据库对照。未见角色拒绝后新登录回读。 |
| GET `/revisions/{revision_id}/trial/saved` | 两个管理员会话查空、查最新和本人历史，200；另一普通办理账号查他人的 `request_key` 得 200 和 `null`。T2 | 未见缺办理权的直接用例；修订取消后 404 是状态约束。T2 | 未见。 | 未见实际外部门员工；另一薪资专员的回执隔离只验证请求编号归属。T2 | 无保存。未见普通角色读本部门最新草稿的正例。 |
| POST `/revisions/{revision_id}/trial/lock` | L1 非管理员有全套权限，200。管理员新登录读取锁定回执和新版明细，员工新登录仍读到原确认工资条。 | L2 缺锁定权或缺试算权各 403；缺重开权或工资查看权的直接用例未见。 | 未见。 | 未见。 | L2 的角色拒绝及随后两项业务拒绝后，已有第二管理员会话读回无回执，数据库逐项核对原工资、个税、修订、当前明细指针、工资条及税账版本。未见逐个角色拒绝后立即新登录核对。L3 另核对写入个税期间中断后的回滚和重试。 |
| GET `/revisions/{revision_id}/trial/lock` | L1 管理员会话读空，锁定后新登录管理员读到完整回执，200；再次登记后仍可查旧回执。 | 该方法未见直接角色拒绝用例。 | 未见。 | 未见。 | 无保存。未见普通有权薪资专员的直接读取正例。 |

- R1、R2 分别为 `apps/api/tests/test_payroll_reopen_requests.py:34` 的 `test_regular_department_role_reopens_only_own_staff_and_can_cancel_and_submit_again`、`:136` 的 `test_batch_preview_distinguishes_each_eligible_person_and_keeps_original_statement`。E1、E2 分别为 `apps/api/tests/test_payroll_reopen_eligibility.py:102`、`:145`，经真实登录取得身份，再直接调用服务函数。
- T1、T2、T3 分别为 `apps/api/tests/test_payroll_reopen_regular_trial.py:130` 的 `test_reopen_trial_endpoint_reads_current_salary_and_leaves_original_payroll_unchanged`、`:210` 的 `test_save_trial_rechecks_current_salary_and_retains_review_history`、`:288` 的 `test_trial_snapshot_keeps_original_issue_and_adjustment_outside_calculation`。既有两个管理员会话见 `apps/api/tests/test_payroll_transactions.py:24`。
- L1、L2、L3 分别为 `apps/api/tests/test_payroll_reopen_relock.py:109` 的 `test_relock_keeps_original_payroll_and_payslip_and_posts_tax_once`、`:221` 的 `test_relock_checks_permissions_latest_saved_trial_and_current_sources`、`:329` 的 `test_relock_failure_after_tax_persists_nothing_and_same_request_can_retry`。L1 的历史预览在 `:209–216`，L2 的拒绝与回读在 `:234–245`。
- 入口实现见 `apps/api/app/api/payroll_reopen.py:61`、`:69`、`:90`、`:102`、`:112`、`:123`、`:140`、`:168`、`:177`。员工范围和金额检查见 `apps/api/app/services/payroll_reopen_eligibility.py:35`，写入前权限复核见 `apps/api/app/services/payroll_reopen.py:26`、`:127`、`apps/api/app/services/payroll_relock.py:30`、`:69`。

## 此前各版的服务器回执

以下各自属于原受测版本。两种服务器设置为 `development` 和 `production`。其中病假管理测试和部门重开测试与相应历史版的测试文件一致，应用及实际运行结论仍以各自原版为准。

- 病假规则和人员核定，`baab245a` 两种设置各 5 项通过，含 M1、M2、M3 的两种等待中变权断言。[专项回执](../payroll-demo-reconciliation/payroll-sick-waiting-role-baab245a.json)
- 病假核对，`1c18aa67` 两种设置各 2 项普通角色专项通过，明确包含 S2。后续 `ccb328a1` 两种设置各 24 项通过，包含同部门、外部门、独立查看及原工资和个税核对。[普通角色专项](../payroll-demo-reconciliation/payroll-sick-ordinary-roles-1c18aa67.json) · [锁定专项](../payroll-demo-reconciliation/payroll-sick-final-lock-ccb328a1.json)
- 部门按人重开，`7053cdad` 两种设置各 48 项通过，包含普通部门角色看本部门员工、登记、取消、原工资条与个税保护。0114 的预览历史回执另待本版核对。[部门角色专项](../payroll-demo-reconciliation/payroll-reopen-department-7053cdad.json)
- 普通工资试算，`8f9169fc` 两种设置各 14 项通过，覆盖缺试算、金额隐藏、错人、已取消及正常试算。保存和回读草稿，`409e0446` 两种设置各 56 项通过，包含历史草稿、请求编号归属和原工资保护。[普通试算专项](../payroll-demo-reconciliation/payroll-reopen-regular-trial-8f9169fc.json) · [草稿专项](../payroll-demo-reconciliation/payroll-reopen-saved-trial-409e0446.json)

## 该版尚缺的角色用例

- 两个重新锁定入口的角色边界，以及锁后预览的历史回执内容，见后续专项记录。GET 缺普通薪资专员正例及直接无权、金额隐藏、越界反例。POST 已有缺锁定、缺试算两项，尚缺金额隐藏、实际外部门员工及拒绝后分开的新登录回读。预览已有普通角色缺重开权、金额隐藏、混选部门三类断言，服务层已有仅越界及缺工资查看检查。
- 试算保存和草稿读取均缺直接角色拒绝和实际部门越界。取消缺无权、金额隐藏，以及拒绝后在任何正常保存前独立查待办。试算虽有缺试算权和金额隐藏，仍缺实际外部门对照。登记越界后缺独立核对外部门修订未建立。
- 病假全公司规则三个入口缺逐项功能授权反例，GET `/rules` 还缺直接部门范围反例。已存在的人员核定及病假复核角色回读覆盖较完整，待同版终态和独立复核。
