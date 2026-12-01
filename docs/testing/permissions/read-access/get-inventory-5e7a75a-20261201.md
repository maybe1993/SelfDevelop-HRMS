# 查询入口逐项核对清单

基座 `5e7a75ad8b1b424572f0a92286db5fe8ce2ab01b`，共 120 个显式 API GET/HEAD。只读源码核对，未运行应用、构建或测试。`STATIC_REVIEW_ONLY` 不等于权限通过。当前可定位真实登录断言源码 27 个入口，仍有 93 个入口未在本清单建立当前真实角色矩阵的证据链接；完整历史证据可能另在仓库，不能把未映射写成漏洞。

详细功能、范围、金额显示、合法例外、源码指纹、断言源码和来源基座见同目录JSON。原171保存清单不改，本表不与其机械相加。

| 编号 | GET路径 | 函数 | 真实登录断言源码 | 本批准备 |
|---|---|---|---|---|
| READ-001 | `/api/v1/payroll/annual-balances/{employee_id}` | `apps/api/app/api/annual_balances.py:54` | `apps/api/tests/test_annual_balances_api.py::test_hidden_readonly_scope_and_locked_month_protect_balances` | — |
| READ-002 | `/api/v1/hr/employees/{employee_id}/annual-payment-plans` | `apps/api/app/api/annual_payments.py:71` | `apps/api/tests/test_annual_payment_plans.py::test_function_amount_and_self_scope_are_separate` | — |
| READ-003 | `/api/v1/payroll/annual-recoveries/{employee_id}` | `apps/api/app/api/annual_recoveries.py:59` | `apps/api/tests/test_annual_recoveries_api.py::test_readonly_hidden_no_function_and_self_scope_use_configured_roles` | — |
| READ-004 | `/api/v1/attendance/import/batches/{batch_no}` | `apps/api/app/api/attendance.py:196` | `apps/api/tests/test_nonpayroll_summary_access.py::test_import_summary_real_role_hides_foreign_mixed_and_unattributed_batches` | — |
| READ-005 | `/api/v1/attendance/import/batches` | `apps/api/app/api/attendance.py:224` | `apps/api/tests/test_nonpayroll_summary_access.py::test_import_summary_real_role_hides_foreign_mixed_and_unattributed_batches` | — |
| READ-006 | `/api/v1/attendance/reconciliation/{work_date}` | `apps/api/app/api/attendance.py:287` | 待建立当前矩阵链接 | — |
| READ-007 | `/api/v1/attendance/settings/period-locks` | `apps/api/app/api/attendance_locks.py:66` | 待建立当前矩阵链接 | — |
| READ-008 | `/api/v1/attendance/schedule` | `apps/api/app/api/attendance_schedule.py:92` | 待建立当前矩阵链接 | — |
| READ-009 | `/api/v1/attendance/holidays` | `apps/api/app/api/attendance_schedule.py:314` | 待建立当前矩阵链接 | — |
| READ-010 | `/api/v1/attendance/leaves` | `apps/api/app/api/attendance_schedule.py:373` | 待建立当前矩阵链接 | — |
| READ-011 | `/api/v1/attendance/leave-types` | `apps/api/app/api/attendance_schedule.py:573` | 待建立当前矩阵链接 | — |
| READ-012 | `/api/v1/attendance/leave-quotas` | `apps/api/app/api/attendance_schedule.py:804` | 待建立当前矩阵链接 | — |
| READ-013 | `/api/v1/attendance/leave-quotas/{quota_id}/review` | `apps/api/app/api/attendance_schedule.py:844` | 待建立当前矩阵链接 | — |
| READ-014 | `/api/v1/attendance/monthly-report` | `apps/api/app/api/attendance_schedule.py:944` | 待建立当前矩阵链接 | — |
| READ-015 | `/api/v1/attendance/overtime-rules` | `apps/api/app/api/attendance_schedule.py:1324` | 待建立当前矩阵链接 | — |
| READ-016 | `/api/v1/attendance/schedule/weekly-warnings` | `apps/api/app/api/attendance_schedule.py:1426` | 待建立当前矩阵链接 | — |
| READ-017 | `/api/v1/attendance/schedule/period-warnings` | `apps/api/app/api/attendance_schedule.py:1450` | 待建立当前矩阵链接 | — |
| READ-018 | `/api/v1/attendance/settings/selector-options` | `apps/api/app/api/attendance_settings.py:52` | 待建立当前矩阵链接 | — |
| READ-019 | `/api/v1/attendance/settings/specialist-candidates` | `apps/api/app/api/attendance_settings.py:100` | 待建立当前矩阵链接 | — |
| READ-020 | `/api/v1/attendance/settings/capabilities` | `apps/api/app/api/attendance_settings.py:128` | 待建立当前矩阵链接 | — |
| READ-021 | `/api/v1/attendance/settings/calendars` | `apps/api/app/api/attendance_settings.py:164` | 待建立当前矩阵链接 | — |
| READ-022 | `/api/v1/attendance/settings/punch-methods` | `apps/api/app/api/attendance_settings.py:243` | 待建立当前矩阵链接 | — |
| READ-023 | `/api/v1/attendance/settings/groups` | `apps/api/app/api/attendance_settings.py:326` | 待建立当前矩阵链接 | — |
| READ-024 | `/api/v1/attendance/settings/makeup-rules` | `apps/api/app/api/attendance_settings.py:460` | 待建立当前矩阵链接 | — |
| READ-025 | `/api/v1/attendance/settings/periods` | `apps/api/app/api/attendance_settings.py:579` | 待建立当前矩阵链接 | — |
| READ-026 | `/api/v1/attendance/settings/alert-rules` | `apps/api/app/api/attendance_settings.py:713` | 待建立当前矩阵链接 | — |
| READ-027 | `/api/v1/attendance/settings/compliances` | `apps/api/app/api/attendance_settings.py:797` | 待建立当前矩阵链接 | — |
| READ-028 | `/api/v1/attendance/settings/exempts` | `apps/api/app/api/attendance_settings.py:891` | 待建立当前矩阵链接 | — |
| READ-029 | `/api/v1/attendance/settings/comprehensive-hours` | `apps/api/app/api/attendance_settings.py:1030` | 待建立当前矩阵链接 | — |
| READ-030 | `/api/v1/attendance/settings/outing-rules` | `apps/api/app/api/attendance_settings.py:1151` | 待建立当前矩阵链接 | `test_outing_settings_read_keeps_whole_person_scope` |
| READ-031 | `/api/v1/auth/me` | `apps/api/app/api/auth.py:259` | 待建立当前矩阵链接 | — |
| READ-032 | `/api/v1/attendance/settings/day-policies/catalog` | `apps/api/app/api/day_policies.py:17` | 待建立当前矩阵链接 | — |
| READ-033 | `/api/v1/attendance/settings/day-policies` | `apps/api/app/api/day_policies.py:24` | 待建立当前矩阵链接 | — |
| READ-034 | `/api/v1/my/attendance/summary` | `apps/api/app/api/employee.py:137` | 待建立当前矩阵链接 | — |
| READ-035 | `/api/v1/my/makeup-hints` | `apps/api/app/api/employee.py:213` | 待建立当前矩阵链接 | — |
| READ-036 | `/api/v1/my/requests` | `apps/api/app/api/employee.py:416` | 待建立当前矩阵链接 | — |
| READ-037 | `/api/v1/my/requests/page` | `apps/api/app/api/employee.py:429` | 待建立当前矩阵链接 | — |
| READ-038 | `/api/v1/my/requests/{instance_id}` | `apps/api/app/api/employee.py:468` | `apps/api/tests/test_approval_field_visibility.py::test_own_request_stays_readable_with_empty_display_settings` | — |
| READ-039 | `/api/v1/my/todo` | `apps/api/app/api/employee.py:506` | `apps/api/tests/test_approval_field_visibility.py::test_normal_reviewer_hidden_title_form_and_actions_then_grant_without_management_expansion` | — |
| READ-040 | `/api/v1/my/contracts` | `apps/api/app/api/employee.py:941` | 待建立当前矩阵链接 | — |
| READ-041 | `/api/v1/my/training` | `apps/api/app/api/employee.py:963` | 待建立当前矩阵链接 | — |
| READ-042 | `/api/v1/my/training/catalog` | `apps/api/app/api/employee.py:984` | 待建立当前矩阵链接 | — |
| READ-043 | `/api/v1/my/training/catalog/{plan_id}/exam` | `apps/api/app/api/employee.py:1102` | 待建立当前矩阵链接 | — |
| READ-044 | `/api/v1/my/requests/{instance_id}/public-outing-source` | `apps/api/app/api/employee.py:1294` | 待建立当前矩阵链接 | — |
| READ-045 | `/api/v1/attendance/exempt-execution` | `apps/api/app/api/exempt_execution.py:33` | 待建立当前矩阵链接 | — |
| READ-046 | `/api/v1/attendance/exempt-review-versions` | `apps/api/app/api/exempt_versions.py:26` | 待建立当前矩阵链接 | — |
| READ-047 | `/api/v1/attendance/exempt-review-versions/sources/{source_id}` | `apps/api/app/api/exempt_versions.py:31` | 待建立当前矩阵链接 | — |
| READ-048 | `/api/v1/flow/business-types` | `apps/api/app/api/flow.py:85` | 待建立当前矩阵链接 | — |
| READ-049 | `/api/v1/flow/templates` | `apps/api/app/api/flow.py:95` | 待建立当前矩阵链接 | — |
| READ-050 | `/api/v1/flow/templates/{template_id}` | `apps/api/app/api/flow.py:187` | 待建立当前矩阵链接 | — |
| READ-051 | `/api/v1/flow/instances` | `apps/api/app/api/flow.py:389` | `apps/api/tests/test_approval_field_visibility.py::test_normal_reviewer_hidden_title_form_and_actions_then_grant_without_management_expansion` | — |
| READ-052 | `/api/v1/flow/designer-options` | `apps/api/app/api/flow.py:511` | 待建立当前矩阵链接 | — |
| READ-053 | `/api/v1/hr/positions` | `apps/api/app/api/hr.py:187` | 待建立当前矩阵链接 | — |
| READ-054 | `/api/v1/hr/roster` | `apps/api/app/api/hr.py:229` | `apps/api/tests/test_personnel_field_visibility.py::test_new_role_hides_personnel_and_basic_dates_without_changing_records` | — |
| READ-055 | `/api/v1/hr/employees/{employee_id}` | `apps/api/app/api/hr.py:424` | `apps/api/tests/test_personnel_field_visibility.py::test_new_role_hides_personnel_and_basic_dates_without_changing_records` | — |
| READ-056 | `/api/v1/hr/contracts/expiring` | `apps/api/app/api/hr.py:602` | 待建立当前矩阵链接 | — |
| READ-057 | `/api/v1/hr/contracts` | `apps/api/app/api/hr.py:697` | 待建立当前矩阵链接 | — |
| READ-058 | `/api/v1/hr/employees/{employee_id}/salary-profiles` | `apps/api/app/api/hr.py:928` | `apps/api/tests/test_salary_profile_history.py::test_history_masks_all_amounts_and_does_not_merge_approval_permission` | — |
| READ-059 | `/api/v1/insurance/policies` | `apps/api/app/api/insurance.py:75` | 待建立当前矩阵链接 | — |
| READ-060 | `/api/v1/insurance/enrollments` | `apps/api/app/api/insurance.py:295` | `apps/api/tests/test_insurance_piecework_visibility.py::test_insurance_nested_results_hidden_grant_revoke_and_no_blind_write` | — |
| READ-061 | `/api/v1/departments` | `apps/api/app/api/org.py:88` | 待建立当前矩阵链接 | — |
| READ-062 | `/api/v1/employees` | `apps/api/app/api/org.py:232` | `apps/api/tests/test_personnel_field_visibility.py::test_new_role_hides_personnel_and_basic_dates_without_changing_records` | — |
| READ-063 | `/api/v1/employees/{employee_id}` | `apps/api/app/api/org.py:282` | `apps/api/tests/test_personnel_field_visibility.py::test_new_role_hides_personnel_and_basic_dates_without_changing_records` | — |
| READ-064 | `/api/v1/staff-options/{purpose}` | `apps/api/app/api/org.py:304` | 待建立当前矩阵链接 | `test_staff_option_read_combines_real_roles_without_granting_function` |
| READ-065 | `/api/v1/attendance/outing-execution` | `apps/api/app/api/outing_execution.py:33` | 待建立当前矩阵链接 | — |
| READ-066 | `/api/v1/attendance/settings/overtime-cap-versions` | `apps/api/app/api/overtime_cap.py:41` | 待建立当前矩阵链接 | — |
| READ-067 | `/api/v1/payroll/schemes` | `apps/api/app/api/payroll.py:123` | 待建立当前矩阵链接 | — |
| READ-068 | `/api/v1/payroll/schemes/{scheme_id}/items` | `apps/api/app/api/payroll.py:143` | `apps/api/tests/test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | — |
| READ-069 | `/api/v1/payroll/variable-catalog` | `apps/api/app/api/payroll.py:566` | 待建立当前矩阵链接 | — |
| READ-070 | `/api/v1/payroll/details/{detail_id}` | `apps/api/app/api/payroll.py:1288` | `apps/api/tests/test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | — |
| READ-071 | `/api/v1/payroll/tasks` | `apps/api/app/api/payroll.py:1350` | `apps/api/tests/test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | — |
| READ-072 | `/api/v1/payroll/my/payslips` | `apps/api/app/api/payroll.py:1534` | `apps/api/tests/test_payroll_field_visibility.py::test_own_payslip_remains_visible_without_management_amount_grant` | — |
| READ-073 | `/api/v1/payroll/my/payslips/{detail_id}` | `apps/api/app/api/payroll.py:1583` | `apps/api/tests/test_payroll_field_visibility.py::test_own_payslip_remains_visible_without_management_amount_grant` | — |
| READ-074 | `/api/v1/payroll/tasks/{task_id}/details` | `apps/api/app/api/payroll.py:1686` | 待建立当前矩阵链接 | — |
| READ-075 | `/api/v1/payroll/tax/policies` | `apps/api/app/api/payroll_tax.py:67` | 待建立当前矩阵链接 | — |
| READ-076 | `/api/v1/payroll/tax/inputs` | `apps/api/app/api/payroll_tax.py:88` | `apps/api/tests/test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | — |
| READ-077 | `/api/v1/payroll/tax/employees/{employee_id}/basis` | `apps/api/app/api/payroll_tax.py:129` | `apps/api/tests/test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | — |
| READ-078 | `/api/v1/payroll/piecework/sheets` | `apps/api/app/api/piecework.py:92` | `apps/api/tests/test_insurance_piecework_visibility.py::test_piecework_all_history_hidden_writes_refused_personal_access_preserved` | — |
| READ-079 | `/api/v1/payroll/piecework/versions/{version_id}` | `apps/api/app/api/piecework.py:181` | `apps/api/tests/test_insurance_piecework_visibility.py::test_piecework_all_history_hidden_writes_refused_personal_access_preserved` | — |
| READ-080 | `/api/v1/payroll/piecework/sheets/{sheet_id}/versions` | `apps/api/app/api/piecework.py:195` | `apps/api/tests/test_insurance_piecework_visibility.py::test_piecework_all_history_hidden_writes_refused_personal_access_preserved` | — |
| READ-081 | `/api/v1/payroll/piecework/my` | `apps/api/app/api/piecework.py:244` | `apps/api/tests/test_insurance_piecework_visibility.py::test_piecework_all_history_hidden_writes_refused_personal_access_preserved` | — |
| READ-082 | `/api/v1/attendance/public-attendance` | `apps/api/app/api/public_attendance.py:43` | 待建立当前矩阵链接 | — |
| READ-083 | `/api/v1/attendance/public-outing-rule-versions` | `apps/api/app/api/public_outing_versions.py:28` | 待建立当前矩阵链接 | — |
| READ-084 | `/api/v1/attendance/public-outing-rule-versions/sources/{source_id}` | `apps/api/app/api/public_outing_versions.py:33` | 待建立当前矩阵链接 | — |
| READ-085 | `/api/v1/rbac/permissions` | `apps/api/app/api/rbac.py:242` | 待建立当前矩阵链接 | — |
| READ-086 | `/api/v1/rbac/field-visibility-catalog` | `apps/api/app/api/rbac.py:259` | 待建立当前矩阵链接 | — |
| READ-087 | `/api/v1/rbac/roles` | `apps/api/app/api/rbac.py:267` | 待建立当前矩阵链接 | — |
| READ-088 | `/api/v1/rbac/users` | `apps/api/app/api/rbac.py:486` | 待建立当前矩阵链接 | — |
| READ-089 | `/api/v1/rbac/data-scopes` | `apps/api/app/api/rbac.py:734` | 待建立当前矩阵链接 | — |
| READ-090 | `/api/v1/rbac/employees` | `apps/api/app/api/rbac.py:756` | 待建立当前矩阵链接 | — |
| READ-091 | `/api/v1/rbac/departments` | `apps/api/app/api/rbac.py:766` | 待建立当前矩阵链接 | — |
| READ-092 | `/api/v1/attendance/rule-versions` | `apps/api/app/api/rule_versions.py:43` | 待建立当前矩阵链接 | `test_existing_rule_version_read_requires_company_manager` |
| READ-093 | `/api/v1/attendance/rule-versions/sources/{source_id}` | `apps/api/app/api/rule_versions.py:50` | 待建立当前矩阵链接 | `test_existing_rule_version_read_requires_company_manager` |
| READ-094 | `/api/v1/attendance/settings/calendar-restriction-versions` | `apps/api/app/api/schedule_calendar.py:75` | 待建立当前矩阵链接 | — |
| READ-095 | `/api/v1/attendance/settings/calendar-restriction-versions/{version_id}/preview` | `apps/api/app/api/schedule_calendar.py:109` | 待建立当前矩阵链接 | — |
| READ-096 | `/api/v1/attendance/settings/edit-window-versions` | `apps/api/app/api/schedule_edit.py:43` | 待建立当前矩阵链接 | — |
| READ-097 | `/api/v1/attendance/settings/edit-window-versions/sources/{source_id}` | `apps/api/app/api/schedule_edit.py:51` | 待建立当前矩阵链接 | — |
| READ-098 | `/api/v1/attendance/settings/overlap-versions` | `apps/api/app/api/schedule_overlap.py:38` | 待建立当前矩阵链接 | — |
| READ-099 | `/api/v1/attendance/settings/overlap-versions/sources/{source_id}` | `apps/api/app/api/schedule_overlap.py:46` | 待建立当前矩阵链接 | — |
| READ-100 | `/api/v1/attendance/settings/period-warning-versions` | `apps/api/app/api/schedule_period.py:42` | 待建立当前矩阵链接 | — |
| READ-101 | `/api/v1/attendance/settings/period-warning-versions/sources/{source_id}` | `apps/api/app/api/schedule_period.py:50` | 待建立当前矩阵链接 | — |
| READ-102 | `/api/v1/attendance/settings/period-warning-versions/periods/{period_id}` | `apps/api/app/api/schedule_period.py:59` | 待建立当前矩阵链接 | — |
| READ-103 | `/api/v1/attendance/settings/weekly-warning-versions` | `apps/api/app/api/schedule_week.py:40` | 待建立当前矩阵链接 | — |
| READ-104 | `/api/v1/attendance/settings/weekly-warning-versions/sources/{source_id}` | `apps/api/app/api/schedule_week.py:48` | 待建立当前矩阵链接 | — |
| READ-105 | `/api/v1/attendance/shifts` | `apps/api/app/api/scheduling.py:168` | 待建立当前矩阵链接 | — |
| READ-106 | `/api/v1/attendance/daily` | `apps/api/app/api/scheduling.py:659` | 待建立当前矩阵链接 | — |
| READ-107 | `/api/v1/attendance/records` | `apps/api/app/api/scheduling.py:725` | 待建立当前矩阵链接 | — |
| READ-108 | `/api/v1/attendance/special-records` | `apps/api/app/api/scheduling.py:840` | 待建立当前矩阵链接 | — |
| READ-109 | `/api/v1/attendance/records/{record_id}/detail` | `apps/api/app/api/scheduling.py:901` | 待建立当前矩阵链接 | — |
| READ-110 | `/api/v1/attendance/recalculation-status` | `apps/api/app/api/scheduling.py:1060` | 待建立当前矩阵链接 | — |
| READ-111 | `/api/v1/attendance/overtime-records/{record_id}/source` | `apps/api/app/api/scheduling.py:1082` | 待建立当前矩阵链接 | — |
| READ-112 | `/api/v1/attendance/public-outing-records/{record_id}/source` | `apps/api/app/api/scheduling.py:1160` | 待建立当前矩阵链接 | — |
| READ-113 | `/api/v1/training/courses` | `apps/api/app/api/training.py:105` | 待建立当前矩阵链接 | — |
| READ-114 | `/api/v1/training/plans` | `apps/api/app/api/training.py:121` | `apps/api/tests/test_nonpayroll_summary_access.py::test_training_summary_real_role_self_unbound_and_function_scope` | — |
| READ-115 | `/api/v1/training/plans/{plan_id}/enrollments` | `apps/api/app/api/training.py:535` | `apps/api/tests/test_nonpayroll_summary_access.py::test_training_summary_real_role_self_unbound_and_function_scope` | — |
| READ-116 | `/api/v1/training/questions` | `apps/api/app/api/training.py:619` | 待建立当前矩阵链接 | — |
| READ-117 | `/api/v1/training/papers/{paper_id}` | `apps/api/app/api/training.py:794` | 待建立当前矩阵链接 | — |
| READ-118 | `/api/v1/training/papers` | `apps/api/app/api/training.py:826` | 待建立当前矩阵链接 | — |
| READ-119 | `/api/v1/training/plans/{plan_id}/exam-paper` | `apps/api/app/api/training.py:907` | 待建立当前矩阵链接 | — |
| READ-120 | `/api/v1/attendance/trip-execution` | `apps/api/app/api/trip_execution.py:33` | 待建立当前矩阵链接 | — |

## 尚未建立当前真实角色矩阵链接的准确列表

以下逐项仍为 `UNMAPPED_CURRENT_REAL_MATRIX`。本批准备不提前改成通过；有真实源码链接的入口同样仍须当前服务器版本验证，金额、功能、范围各维度不能互相替代。

- READ-006 `GET /api/v1/attendance/reconciliation/{work_date}`
- READ-007 `GET /api/v1/attendance/settings/period-locks`
- READ-008 `GET /api/v1/attendance/schedule`
- READ-009 `GET /api/v1/attendance/holidays`
- READ-010 `GET /api/v1/attendance/leaves`
- READ-011 `GET /api/v1/attendance/leave-types`
- READ-012 `GET /api/v1/attendance/leave-quotas`
- READ-013 `GET /api/v1/attendance/leave-quotas/{quota_id}/review`
- READ-014 `GET /api/v1/attendance/monthly-report`
- READ-015 `GET /api/v1/attendance/overtime-rules`
- READ-016 `GET /api/v1/attendance/schedule/weekly-warnings`
- READ-017 `GET /api/v1/attendance/schedule/period-warnings`
- READ-018 `GET /api/v1/attendance/settings/selector-options`
- READ-019 `GET /api/v1/attendance/settings/specialist-candidates`
- READ-020 `GET /api/v1/attendance/settings/capabilities`
- READ-021 `GET /api/v1/attendance/settings/calendars`
- READ-022 `GET /api/v1/attendance/settings/punch-methods`
- READ-023 `GET /api/v1/attendance/settings/groups`
- READ-024 `GET /api/v1/attendance/settings/makeup-rules`
- READ-025 `GET /api/v1/attendance/settings/periods`
- READ-026 `GET /api/v1/attendance/settings/alert-rules`
- READ-027 `GET /api/v1/attendance/settings/compliances`
- READ-028 `GET /api/v1/attendance/settings/exempts`
- READ-029 `GET /api/v1/attendance/settings/comprehensive-hours`
- READ-030 `GET /api/v1/attendance/settings/outing-rules`
- READ-031 `GET /api/v1/auth/me`
- READ-032 `GET /api/v1/attendance/settings/day-policies/catalog`
- READ-033 `GET /api/v1/attendance/settings/day-policies`
- READ-034 `GET /api/v1/my/attendance/summary`
- READ-035 `GET /api/v1/my/makeup-hints`
- READ-036 `GET /api/v1/my/requests`
- READ-037 `GET /api/v1/my/requests/page`
- READ-040 `GET /api/v1/my/contracts`
- READ-041 `GET /api/v1/my/training`
- READ-042 `GET /api/v1/my/training/catalog`
- READ-043 `GET /api/v1/my/training/catalog/{plan_id}/exam`
- READ-044 `GET /api/v1/my/requests/{instance_id}/public-outing-source`
- READ-045 `GET /api/v1/attendance/exempt-execution`
- READ-046 `GET /api/v1/attendance/exempt-review-versions`
- READ-047 `GET /api/v1/attendance/exempt-review-versions/sources/{source_id}`
- READ-048 `GET /api/v1/flow/business-types`
- READ-049 `GET /api/v1/flow/templates`
- READ-050 `GET /api/v1/flow/templates/{template_id}`
- READ-052 `GET /api/v1/flow/designer-options`
- READ-053 `GET /api/v1/hr/positions`
- READ-056 `GET /api/v1/hr/contracts/expiring`
- READ-057 `GET /api/v1/hr/contracts`
- READ-059 `GET /api/v1/insurance/policies`
- READ-061 `GET /api/v1/departments`
- READ-064 `GET /api/v1/staff-options/{purpose}`
- READ-065 `GET /api/v1/attendance/outing-execution`
- READ-066 `GET /api/v1/attendance/settings/overtime-cap-versions`
- READ-067 `GET /api/v1/payroll/schemes`
- READ-069 `GET /api/v1/payroll/variable-catalog`
- READ-074 `GET /api/v1/payroll/tasks/{task_id}/details`
- READ-075 `GET /api/v1/payroll/tax/policies`
- READ-082 `GET /api/v1/attendance/public-attendance`
- READ-083 `GET /api/v1/attendance/public-outing-rule-versions`
- READ-084 `GET /api/v1/attendance/public-outing-rule-versions/sources/{source_id}`
- READ-085 `GET /api/v1/rbac/permissions`
- READ-086 `GET /api/v1/rbac/field-visibility-catalog`
- READ-087 `GET /api/v1/rbac/roles`
- READ-088 `GET /api/v1/rbac/users`
- READ-089 `GET /api/v1/rbac/data-scopes`
- READ-090 `GET /api/v1/rbac/employees`
- READ-091 `GET /api/v1/rbac/departments`
- READ-092 `GET /api/v1/attendance/rule-versions`
- READ-093 `GET /api/v1/attendance/rule-versions/sources/{source_id}`
- READ-094 `GET /api/v1/attendance/settings/calendar-restriction-versions`
- READ-095 `GET /api/v1/attendance/settings/calendar-restriction-versions/{version_id}/preview`
- READ-096 `GET /api/v1/attendance/settings/edit-window-versions`
- READ-097 `GET /api/v1/attendance/settings/edit-window-versions/sources/{source_id}`
- READ-098 `GET /api/v1/attendance/settings/overlap-versions`
- READ-099 `GET /api/v1/attendance/settings/overlap-versions/sources/{source_id}`
- READ-100 `GET /api/v1/attendance/settings/period-warning-versions`
- READ-101 `GET /api/v1/attendance/settings/period-warning-versions/sources/{source_id}`
- READ-102 `GET /api/v1/attendance/settings/period-warning-versions/periods/{period_id}`
- READ-103 `GET /api/v1/attendance/settings/weekly-warning-versions`
- READ-104 `GET /api/v1/attendance/settings/weekly-warning-versions/sources/{source_id}`
- READ-105 `GET /api/v1/attendance/shifts`
- READ-106 `GET /api/v1/attendance/daily`
- READ-107 `GET /api/v1/attendance/records`
- READ-108 `GET /api/v1/attendance/special-records`
- READ-109 `GET /api/v1/attendance/records/{record_id}/detail`
- READ-110 `GET /api/v1/attendance/recalculation-status`
- READ-111 `GET /api/v1/attendance/overtime-records/{record_id}/source`
- READ-112 `GET /api/v1/attendance/public-outing-records/{record_id}/source`
- READ-113 `GET /api/v1/training/courses`
- READ-116 `GET /api/v1/training/questions`
- READ-117 `GET /api/v1/training/papers/{paper_id}`
- READ-118 `GET /api/v1/training/papers`
- READ-119 `GET /api/v1/training/plans/{plan_id}/exam-paper`
- READ-120 `GET /api/v1/attendance/trip-execution`
