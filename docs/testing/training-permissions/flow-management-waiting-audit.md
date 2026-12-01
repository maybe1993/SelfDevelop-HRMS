# 审批流程维护和终止的等待保护核对

本批只读审计 `flow.py` 及实际调用的服务，新增独立服务器检查，不改生产应用，不修改任何正在受测的文件。本机没有构建、测试或服务，服务器和Safari仍由主任务统一安排。

## 当前保护链

| 入口 | 已有保护 | 本批静态观察及范围 |
| --- | --- | --- |
| `create_template` | 初始 `flow:write`、业务类型/定义校验、重复类型检查 | 新建模板、版本、节点并切换版本指针；未见实际写入等待后的登录复核；准备相同业务类型的真实唯一等待 |
| `update_template` | 初始 `flow:write`、目标存在 | 分别有只改名、改草稿定义、已发布后新增草稿三个写入分支；准备主记录、节点删除和新增版本引用三种等待 |
| `publish_template` | 初始 `flow:write`、纯逻辑定义校验 | 修改版本发布信息及模板状态；未见等待后登录复核；准备版本记录实际等待 |
| `delete_template` | 初始 `flow:write`、发布状态及进行中实例检查 | 删除模板及随之删除的版本/节点；准备版本删除的实际等待；发布/运行中拒绝分支不硬做等待反例 |
| `terminate_instance` | 初始 `flow:write`、按人员范围查询并锁实例、按原主体核对审批内容可见 | 锁等待后未见登录和当前范围复核；更新实例、调用请假额度释放、取消待办、追加终止日志后提交；分别准备实例、待办、额度三个阶段的真实等待 |
| `validate_template` | 初始 `flow:write`、存在及定义校验 | 只读返回校验结果，无业务写入，不纳入写入等待漏洞 |

服务内部也已核对：`approval_template.validate_definition/validate_business_type` 是纯逻辑；`_sync_node_defs` 是关联节点删除及新增，没有认证复核。`leave_actions.apply_leave_usage` 只转换额度错误并回滚；`leave_usage.release_instance` 会按员工及额度顺序取记录并释放预占，没有当前登录复核。终止入口没有调用审批引擎内另一个带管理员参数的终止函数，不能把该引擎的纯逻辑测试当作这个HTTP入口的登录保护。

以上仍是静态疑点，不是已复现漏洞。模板“停用同类其他已发布模板”分支在当前 `business_type` 唯一约束下没有可合法并存的其他模板，本批不损坏约束来硬造该分支。

## 已有实际证据与不重复的边界

`docs/testing/field-visibility/approval-r4/api-foundation-verification.json` 记录旧候选 `field-approval-final-435be87-20261130-r4`、镜像 `sha256:ba5f3d0304c82752a70d36c453293fd043c052b3a9bfbb1e0b8926518a439137`，两设置各10项专项通过。该10项由 `test_approval_field_visibility.py` 的审批内容显示检查和 `test_role_configuration_race.py` 的角色设置交错检查组成，范围明确为 `APPROVAL_DISPLAY_AND_ROLE_RACE_TARGETED_ONLY`，不是完整审批或当前候选验收。

审批内容测试真实验证了初始隐藏内容403、管理范围外404、旧登录失效、正常审批及本人读取；其中没有持有模板、版本、实例或待办后再收权的等待检查。角色交错测试确实观察数据库等待，但对象是RBAC角色/账号保存及等待时改口令，不是流程模板或终止请求。本批不重写它们的断言，也不再重复初始403/404。

旧 `test_hs01_extension.py` 还有按人员范围拒绝终止和一个允许终止的合并正向用例；它是指定主体的范围矩阵，不是本批真实登录等待证明。以后如需修复终止登录保护，应仅在这个旧范围用例明确处理其模拟身份，不能全局屏蔽认证。本批没有修改旧夹具。

## 新增20项准备

文件 `apps/api/tests/test_flow_management_waiting_access.py`，节点 `test_flow_management_writes_recheck_after_actual_wait`。

九种操作各有正常及收回维护许可的对照，共18项：

```text
template_create / template_name / template_draft_definition / template_new_version
template_publish / template_delete
terminate_instance / terminate_node / terminate_quota
```

另在终止实例的初始实例等待中分别收回全公司人员范围、收回审批内容显示，共2项，总计20项。全部使用正常账号和正常管理员设置接口，不模拟认证，不直接修改角色或登录版本。

正常对照必须实际保存且逐字段核对原资料：模板创建只增加对应模板、版本、规范节点；草稿更新只替换该版本的定义和节点；新版保留旧已发布版本；发布只变更发布信息与状态；删除只删除自己的草稿与子记录。终止应改实例为终止、取消原待办、仅增加一条含原因的终止日志，申请内容保留；请假额度样本还应将原1天预占释放为0，已用1天、发放5天和原计算依据保持。

收权后预期401，模板、版本、节点、实例、日志、额度和员工的全部原字段与时间戳保持，不增加记录。每项必须观察请求确实在数据库等待，才能执行收权；没有实际等待应记为准备失败。新建模板的未提交占用事务最终回滚，让正常请求真能201创建，避免把重复冲突的拒绝误当权限保护。证明标记 `FLOW_MANAGEMENT_WAIT_ACCESS`，只含操作、收权类型、状态和资料是否保持，不含员工内容或口令。

夹具只在隔离库选择空闲的合法业务类型，新建自己的模板、两名合成员工、两个待批实例和一份匹配的额度预占；若空闲业务类型不足，明确报准备失败，绝不覆盖原模板。只对自身资料清理。请假额度释放样本检查的是已有预占的解除，不调用新申请、审批完成、工资或排班计算，也不声称这些业务已验收。

## 服务器安排和依赖

建议主任务选择流程代码未改的原不可变镜像，将新文件单独只读挂载，不改变冻结来源，不启动重复完整检查：

```text
python -m pytest /app/tests/test_flow_management_waiting_access.py -q -s -p no:cacheprovider
```

依赖已有迁移及隔离数据库/Redis登录配置、`test_hs02_sessions.accounts`、`rbac_client.patch_role`、`test_training_write_access.wait_for_holder`（仅复用实际等待观测，不依赖或创建培训夹具）及它们的公共配置。本文件自己维护独立模板/人员/实例，无工资模块或旧审批字段夹具依赖。

当前状态 `PREPARED_NOT_RUN`，未提交生产修复。此次静态清点与20项准备不代表任何新通过结论，也不代表模板、审批、角色或全系统验收完成；员工自助审批、其他业务生效来源和其他参数组合保留各自检查范围。
