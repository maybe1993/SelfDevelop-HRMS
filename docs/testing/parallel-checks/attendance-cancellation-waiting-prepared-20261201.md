# 撤销补卡、取消加班及公出：较晚等待期间收权检查准备

状态：`PREPARED`。本轮只读审查并准备独立新检查，不改应用、现有辅助函数、三个基础模拟身份夹具或已冻结组合。没有在本地或服务器运行测试。

静态审查范围为 `scheduling.revoke_makeup_punch`、`cancel_overtime`、`cancel_public_outing` 及其完成服务。现有 `test_makeup_transactions`、`test_overtime_transactions`、`test_public_outing_transactions` 已有真实申请、审批、并发和故障回滚检查，但尚未找到这些管理撤销入口在较晚等待期间收回角色功能或范围的等价证据。现有保护包括输入闸门、目标行锁、可信审批来源和锁定期间校验；本轮未发现最终登录复核。这个静态观察不表示已经复现漏洞，须先保留未修改应用的服务器结果。

新增 `apps/api/tests/test_attendance_cancellation_waiting_access.py`，三个入口各正常、收回写入功能、缩为仅本人，共九项。

| 入口 | 独立事务持有的记录 | 实际较晚等待 |
| --- | --- | --- |
| 撤销同单双侧补卡 | 同单下班卡 | 上班卡目标已锁、双卡来源已核对后，末尾 `flush` 更新下班卡时等待；`stored_cards` 本身只是查询，不称它有行锁 |
| 取消加班 | `OvertimeApprovalEffect` | 目标加班记录已锁后，再等待原审批生效凭据 |
| 取消外出 | `PublicOutingApprovalEffect` | 目标公出记录已锁后，再等待原审批生效凭据 |

持有者均真实 `FOR UPDATE`，按 PostgreSQL `pg_blocking_pids` 确认待处理请求在等待这个独立事务后，才收回角色功能或范围。没有观察到实际等待必须报错，不能靠固定休眠或服务替换模拟。本批公出选择外出类型，不以此替代出差及其他来源分支检查；补卡选择已批准双卡，不代表设备原卡更正全部完成。

## 真实来源与经办

直接复用已经存在的 `makeup_transaction`、`overtime_transactions`、`public_outing_transactions`，它们共用 `concurrent_requests` 和真实 `accounts`。模板、规则和归属准备沿用原公开夹具；申请由正常员工 Cookie 提交，另一个管理员 Cookie 正常批准。补卡使用原 `both_punches()`，不手工写已批准状态、生效凭据、补卡或审批结果，也不替换当前权限。

另经正常角色与建号接口创建唯一普通经办角色、唯一账号，明确配置全公司查看及写入权限；账号完成首次修改口令再重新登录。它既不是申请人，也不是原审批管理员，没有绑定原员工，且确认不是超级管理员。因此改为仅本人后不能借“仍是本人员工”继续处理该来源。收权由原管理员通过正常角色接口执行，真实请求不安装旧模拟客户端适配。

## 正常与拒绝的完整结果

快照对服务器隔离库中 26 类相关业务表逐行逐列读取，包括员工、原模板及版本、申请、审批节点、批准日志、抄送、唯一生效凭据、打卡、考勤特殊记录、变化依据、导入批次、班次、排班、日报、月报、请假及额度、补卡规则、期间锁定和归属方案。角色配置及正常登录衍生内容不混作业务差异。

正常撤销双卡只允许两张原卡增加相同的撤销人、原因和时间，以及保存时间变化；两张卡一起处理，原申请和审批结果保留。正常取消加班、公出只允许原记录变为已取消、原凭据单独追加取消信息和保存时间；加班按现有规则增加一条对应变化依据，公出本批不增加考勤分钟变化。其他相关表和所有原字段必须保持。

等待中收回写入功能或缩为仅本人后，旧登录预期 `401` 或范围不可见 `404`，前后全部业务快照相同。经办角色和账号仅本次创建，结束先清自身绑定、角色及登录缓存，再由原来源夹具按原顺序清理其模板、审批、凭据、原卡及基础资料，不改共用夹具清理逻辑。

准确执行依赖：`test_hs02_sessions.py::accounts`、`test_request_contract.py::concurrent_requests`、`test_makeup_transactions.py::makeup_transaction/both_punches/approve`、`test_overtime_transactions.py::overtime_transactions`、`test_public_outing_transactions.py::public_outing_transactions`、`test_training_write_access.py::wait_for_holder` 和 `rbac_client.py::patch_role/post_account`。正常来源夹具本身还引用既有工资计税和外部导入准备辅助文件，原样复用，不将它们当作本批工资或设备验收。

后续由主任务统一在原镜像服务器临时库先收集正常对照及反例，再决定是否修复。现有班次与设置另路推进；本批不代表全部考勤权限、工资、Safari 或正式发布完成。
