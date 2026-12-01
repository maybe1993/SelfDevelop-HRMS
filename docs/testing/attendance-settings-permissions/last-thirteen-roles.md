# 余13入口的第二批：53项角色及保存前撤权检查

本提交只新增独立测试和本说明，不改应用、已有测试、私有身份适配或前一批26项真实等待文件。它复用 `5e1a86c` 新私有资料夹具，依赖文件 `test_last_thirteen_settings_waiting_access.py` 的SHA-256为 `1ea1fe6dc40899676d084f75dfec1d92561bddaa9ab3a421cff135cb08b2c7fd`。

新文件 `apps/api/tests/test_last_thirteen_settings_roles.py` 共准备53项，三个部分独立标记，全部真实Cookie、普通独立角色、正常管理员配置，不模拟权限或身份。它们没有观察数据库在途等待，不能拿任何通过结果替代前一批26项的结论。

## 功能角色39项

13个函数分别以读写、只读、没有此功能三类角色检查，共39项：

```text
create_punch_method
create_alert_rule / update_alert_rule
create_makeup_rule / create_period / create_exempt
create_compliance / update_compliance
create_comprehensive_hours / update_comprehensive_hours / enable_comprehensive_hours
create_outing_rule / update_outing_rule
```

读写角色应正常读取并201/200保存，完整申报及原记录逐字段核对；只读角色仍可读取，但写入403且全部原记录保持；没有功能的角色读取、写入都403。新建不得留下未授权的配置，修改/启用不得改原状态、范围或更新时间。证明标记 `LAST_SETTINGS_ROLE_MATRIX`。

普通角色明确没有额外字段显示许可。现有显示目录没有考勤设置上下文，源设置中的小时阈值不是工资金额，本批不另造新的隐藏小时或源设置字段权限，不授工资/社保许可来绕开原限制。

## 当前人员范围10项

有人员关联的10个函数使用真实本部门角色：本部另一员工或明确部门/排除员工的合法配置能保存；外部原记录、外部新引用及包含本部和外部的混合引用均404，整条原记录保持，不能裁剪后保存。修改/启用还比较范围外与未知记录的提示相同。

分组为补卡新建、周期新建、豁免新建、合规新建/修改、综合工时新建/修改/启用、公出新建/修改。全局打卡方式及提醒3个函数按现有功能许可检查，不擅自加人员范围新口径。正常控制必须证明本部关联实际保存，不能只做拒绝；列表也不得混入外部原配置。证明标记 `LAST_SETTINGS_CURRENT_SCOPE_MATRIX`。

## 客户端准备后、保存请求开始前撤权4项

四个暂未找到可靠业务SQL等待的新建入口：打卡方式、提醒、合规、综合工时。先以正常角色GET页面资料、在客户端准备完整输入，此时**尚未发起保存请求**；管理员通过正常角色接口撤回维护许可，然后才POST原输入。旧Cookie应401，重新登录后的只读Cookie可读取但写入403，全部原记录保持且无新配置。

不暂停请求内部，不插入sleep/hook，不模拟认证，也不宣称观察到了数据库阻塞。证明标记 `LAST_SETTINGS_CLIENT_PRE_SAVE_REVOKE`，明确 `phase=client_prepared_before_http_save`、`database_wait_observed=false`、`inflight_protection_verified=false`。即使这4项全部通过，也只证明保存前撤权及旧表单处理，四入口的“请求已在途后撤权”仍未验证。

## 数据与服务器安排

复用前一批独立配置/员工资料，原字段全量核对，仍不创建审批、请假、打卡、AttendanceChange、执行版本或工资。提醒的新行只按本次请求明确返回的ID登记和清理；其他来源按私有前缀或本夹具目标清理，不清空他人历史。旧完整/普通角色检查结果不用于替代本批。

由主任务在选定不可变来源、隔离数据库/Redis及原迁移配置下，单独只读挂载两个新文件后执行本文件：

```text
python -m pytest /app/tests/test_last_thirteen_settings_roles.py -q -s -p no:cacheprovider
```

需要保留依赖的前一批文件原哈希，但本命令不选择其中的等待测试，因此53项和26项分别报告。测试节点为 `test_last_thirteen_complete_role_feature_matrix`（39）、`test_last_ten_scoped_settings_allow_own_and_refuse_foreign_or_mixed_whole_record`（10）、`test_client_prepared_before_http_save_then_revoked_is_not_an_inflight_wait`（4）。依赖另有原 `accounts`、`rbac_client`、`wait_for_holder` 模块加载及公共配置，不依赖旧身份矩阵或私有认证适配。

当前 `PREPARED_NOT_RUN`，没有新增通过或漏洞结论。本机只做静态检查，未运行测试、构建或服务，不操作服务器/Safari与冻结目录。生产修复仍由主任务按实际结果独立安排。
