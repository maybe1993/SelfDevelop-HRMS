# 附件、下载、导出和汇总权限核对

本批只检查现有已确认的角色功能、人员范围及字段显示目录，没有新增业务权限口径。生产应用未改，本机未运行构建、测试或服务；主任务现有服务器检查保持原状。

## 附件和下载的实际范围

- `Contract.file_url` 目前只是数据库字段。人事详情及合同列表未返回该字段，未发现合同附件上传、下载或文件服务实现。应继续列为功能待补，不能写成下载权限已验收。
- 未发现人员档案、合同、社保或工资资料的导出接口，也未发现对应文件下载服务。旧 `permissions.py` 注释提及导出另控，不是功能已经实现的证据。
- 现有浏览器下载只有考勤导入问题CSV与计件空白模板。前者取自当前上传文件的导入前检查结果，服务端不提供下载他人问题文件的入口；后者只有公开列名，不含员工或金额记录。
- 导入页面按账号、角色和范围变更重建状态；已有 `shift-import-permission.test.tsx` 真实页面组件检查涵盖只读入口及旧文件/旧检查响应清除。`csv.test.ts` 只证明CSV生成和转义，不能当作角色权限检查。

以上属于静态范围核对，不能以“没有找到接口”替代未来新增附件或导出功能的权限验收。

## 已有汇总和字段保护覆盖，不重复新增等价用例

| 内容 | 现有检查 | 已有真实证据及限制 |
|---|---|---|
| 人员列表总数、合同列表及到期提醒按可见员工统计 | `test_hs01_scope.py::test_lists_counts_and_contract_alerts_share_scope`、`test_pagination_keyword_and_department_do_not_expand_scope` | 人员范围矩阵覆盖；其中模拟主体只证明范围判定，不能代替真实登录 |
| 人员联系方式、个人日期、工龄、备注等隐藏 | `test_personnel_field_visibility.py` | 正常账号登录后的显示、授权、收回、原值保留；历史personnel-api-r2两设置各240通过 |
| 社保个人基数、各险种及单位/个人合计隐藏 | `test_insurance_piecework_visibility.py::test_insurance_nested_results_hidden_grant_revoke_and_no_blind_write` | 正常账号登录，社保页面和预览同样隐藏，授权与收回及不串审批入口已有断言 |
| 工资任务金额合计、分项公式和嵌套说明隐藏 | `test_payroll_field_visibility.py::test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke` | 正常账号登录直接检查任务合计与详情；多角色同入口合并另有真实断言。本批不改工资或重复写该组测试 |
| 审批列表及填写内容隐藏、本人访问 | `test_approval_field_visibility.py` | 正常账号登录检查标题/表单/动作及本人访问；金额和个人信息分别按既有目录处理 |
| 跨部门、未关联问题行的导入批次统计 | `test_hs01_extension.py::test_ambiguous_and_mixed_batches_do_not_expose_totals` | 已有模拟主体矩阵，下面补正常登录后的实际角色读取 |

上述历史证据见 `docs/testing/field-visibility/personnel-api-r2/api-foundation-verification.json`、`field-final-r2/api-foundation-verification.json` 及 `field-final-254882c-20261130-r2/api-full-verification.json`。后两者分别为最终消费者专项两设置各14、同版完整各2234通过；均只属于各自历史版本，不替代当前新组合版本或全系统验收。

## 新增2项真实登录补验，未改应用

`apps/api/tests/test_nonpayroll_summary_access.py` 复用已经存在的 `test_hs02_sessions.accounts`、`test_training_write_access.training_writer/login_role/snapshot` 和 `rbac_client.patch_user`，不使用工资夹具或认证模拟。

1. `test_training_summary_real_role_self_unbound_and_function_scope`：公司范围看到本计划2名报名者；改为本人只看到1人；取消员工关联后计数0、明细空；没有查看培训功能时拒绝。旧登录失效，原报名记录保持。
2. `test_import_summary_real_role_hides_foreign_mixed_and_unattributed_batches`：公司范围正常回读4个专用批次；本人范围只看到完整归属本人的1个批次，范围外、混合部门和含未关联问题行的批次与未知批次均404；只配考勤查看权限仍不能读取导入历史，原打卡与批次保持。

这两项补的是“正常登录后实际角色对应汇总数量”的证据缺口。静态阅读未发现这两个读取路径已经泄露数据，不能提前写成已复现漏洞或修复通过。当前状态 `PREPARED_NOT_RUN`，服务器由主任务统一排队。

## 2026-12-01 首轮补验准备错误，另存修正重验

主任务25738收集任务终态0，但业务检查实际退出1，仅执行开发设置：导入批次项通过；培训项在清关联后检查旧登录失效时得到200，尚未执行未关联员工的0人和后续缺功能断言。公司2人与本人1人的正常角色计数已走过，不能把未到达的部分记为通过。

原因是本测试把 `employee_id=None` 当作清除账号关联。现有账号接口为兼容旧调用，将空值解释为保留原关联；明确清除必须使用 `clear_employee=True`。因此这一失败属于检查准备错误，没有真实清关联或触发登录失效，不能认定为系统漏收权。

修正只改测试：使用明确清关联请求，再通过正常管理员账号按编号读取账号，确认 `employee_id` 已为空，之后才重新登录、检查旧登录失效和未关联人员计数。生产应用及导入批次补验没有改动。原3bc4a61来源及失败记录保留，原文件SHA-256为 `2f4919f7af3df2821c708323a76ce147b67e5b69bee42944e615787fe3755c06`；新来源须在同一整合镜像上重新核对两种运行设置后另记结果。
