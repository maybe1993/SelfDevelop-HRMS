# 员工申请接口约定 v1

> 2026-10-30更新：请假天数改为服务器按假别及排班计算。旧客户端可传days作为兼容输入，但不能用它指定扣减天数；不传时也可提交。申请快照保存实际days和系统生成的_leave_charge，重试仍核对原始输入内容。新占用、释放和历史旧账边界见[额度交付记录](leave-quota-2026-10-30.md)。下文其他类型沿用原约定。

适用于员工申请创建和驳回重提。这里只说明输入和重复提交保护；审批完成后的业务记账未实现。

创建请求继续使用原来的request_type、title、detail，可额外传request_id（UUID）。客户端每次打开新表单生成一个标识，失败重试沿用，成功后清除；关闭后重新打开产生新标识。标识不跨页面重载持久保存，不能据此承诺所有情况下绝无重复。

同账号相同request_id、类型、标题和规范化内容返回原实例；内容不同返回409。规范化包括日期、默认时间和Decimal字符串，例如1.00与1统一为"1"。旧客户端不传request_id时，以账号、服务器当日和全部规范化内容生成固定长度重试键；完全相同申请同日会合并，次日不沿用。并发创建使用事务级数据库锁。

| 类型 | detail必填字段 |
|---|---|
| leave | leave_type、start_date、end_date；start_time/end_time可选，默认00:00/24:00；days仅为旧客户端兼容输入 |
| overtime | ot_date、start_time、end_time、hours、ot_kind |
| business_trip | start_date、end_date、destination |
| outing | date、start_time、end_time、destination；跨天请使用出差 |
| compensatory | date、hours |
| makeup | date、punch_type、time |

日期格式YYYY-MM-DD，时间HH:mm；只有结束时间允许24:00。请假天数大于0且不超过366，小时数大于0且不超过24。加班起止不能相同，结束早于开始可表示跨夜；这不是实际加班时长/额度政策核定。说明note可选，最长2000字，detail序列化后不得超过64KiB。其他七类暂保留通用业务内容，只执行大小、系统字段和身份保护，尚无逐类完整契约。

服务器保存可信employee_id、employee_no、applicant_name、request_type、title及_request元数据。来源使用独立UUID，business_id形如myreq-UUID；_request含version、source_id、client_request_id、owner_employee_id、payload_hash。表单禁止提交这些字段，也禁止嵌套系统字段或以下划线开头的键。

重提先锁定原实例，仅本人被驳回申请可继续；重新校验合并后的完整业务内容，再更新待办。来源和申请人保留，首次payload_hash不变以支持旧网络请求重试，last_payload_hash记录重提内容。旧单保留旧business_id及重试键，来源由实例确定性生成；不信任历史表单自带元数据，身份不一致返回409，历史缺标题时明确显示“历史申请（原记录未保存标题）”。

字段错误返回422并给出可读提示，重试内容或身份冲突返回409。权限和会话校验仍在原入口执行。此约定不替代假期余额、排班、重叠、补卡限次限时等业务校验，也不表示已实现审批后业务回写。
