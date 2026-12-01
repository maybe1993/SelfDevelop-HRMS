# 余13入口的第一批：9个真实等待入口，26项

前一批六入口18项已由主任务在服务器17248确认：8正常通过，10收权/缩范围失败，没有准备错误；失败日志SHA-256 `841e6e220ec35cf2e5b1bf2527bdb354175a2f6d368c057feef0f69fc9b56179`，其中两次新增201及其余200均实际改变业务。原通用汇总的 `-none]` 识别问题另存修正分类，不改业务结果。那六个入口的生产修复交另一考勤任务，本批不改应用或原18项文件。

本批继续余13入口中的9个确有等待条件的入口。新文件 `apps/api/tests/test_last_thirteen_settings_waiting_access.py`，只新增私有合成资料夹具、申报数据及真实检查，不改已有应用、helper、测试或三个基础夹具。其数据函数也会供下一次独立角色检查复用，但本次只执行下面26项。

## 真实等待位置

| API函数 | 用例简称 | 等待条件 |
| --- | --- | --- |
| `create_makeup_rule` | `create_makeup` | 原考勤来源事务锁 |
| `create_period` | `create_period` | 原考勤来源事务锁；更晚的名称唯一等待另列未覆盖 |
| `create_outing_rule` | `create_outing` | 原考勤来源事务锁 |
| `update_outing_rule` | `update_outing` | 原考勤来源事务锁；原版本/锁定保护保留 |
| `update_alert_rule` | `update_alert` | 已存在提醒配置行 |
| `update_compliance` | `update_compliance` | 已存在排班合规来源行 |
| `update_comprehensive_hours` | `update_comprehensive` | 已存在综合工时来源行 |
| `enable_comprehensive_hours` | `enable_comprehensive` | 从disabled改active的现有行；不拿已启用的无变化分支冒充写入等待 |
| `create_exempt` | `create_exempt` | 独立事务先插入相同employee目标但不提交，正常查询不可见，实际INSERT等 `uq_att_exempt_target`；占用事务最后回滚，让正常请求真实创建 |

每个入口各1项正常、1项撤回维护许可，共18项；其中除全局提醒配置外的8个入口各再加一次等待中将全公司范围改为仅本人，共26项。所有范围目标都是真实新建员工：经办和本部另一员工在A，另有B员工；原申报指向A的另一员工或明确部门/排除员工，不靠空范围或不存在ID触发拒绝。

角色由正常管理员配置，普通账号真实登录、真实Cookie，明确不授工资、社保或额外字段显示许可。看到数据库实际锁等待后才收权；没有实际等待就记录准备失败。预期正常201/200并保存完整申报内容、其他原设置及员工字段保留；收权401且所有原字段/时间戳保持，不增加任何设置。输出证明标记为 `LAST_NINE_SETTINGS_DATABASE_WAIT`，仅含操作、等待类型、收权方式、状态和资料是否保持。

## 合成资料及正常对照

私有夹具只建立两个部门、三个员工及原打卡方式/提醒/补卡/周期/合规/综合工时/公出/豁免来源。综合工时原行明确disabled，正常启用才能证明真实状态变化；提醒修改17:00至17:30、合规周预警35至40小时、综合工时160至168小时、公出起算30至45分钟，都是来源配置，不执行通知、考勤、审批、额度或工资结算。

周期起止1—31日、部门及排除员工明确；补卡只用普通单侧参数，不开启双侧或更正；公出阈值/步长/上限为有效值。没有伪造审批、请假、打卡、AttendanceChange或启用执行版本。名单等JSON值不是数据库外键；新增豁免只使用真正的唯一约束，不拿员工行锁假充。

所有原来源、外部部门控制行及员工逐字段快照。无名称的提醒配置只记录自己控制行及本测试请求明确返回的新ID，清理按这些ID；有名称来源按本夹具唯一前缀清理，豁免仅清理自己三名员工的目标。不会按任意员工或整表清空历史。

## 余4个无可靠等待入口

`create_punch_method`、`create_alert_rule`、`create_compliance`、`create_comprehensive_hours` 仍没有找到可靠业务SQL等待条件，本批不执行它们，不用人工sleep或内部hook制造“在途”证据。下一提交另做完整角色对照，以及客户端准备好输入后、保存请求尚未开始时的撤权检查；后者必须明确是“保存前撤权”，不能代替数据库等待结论。

现有字段显示目录没有考勤设置上下文；配置的小时阈值不是工资金额。本批不自造“隐藏小时/隐藏普通设置”的新权限口径，继续按已有功能和完整关联范围控制。

## 服务器安排与依赖

由主任务选择上述九个应用函数未改的不可变来源，单独只读挂载：

```text
python -m pytest /app/tests/test_last_thirteen_settings_waiting_access.py -q -s -p no:cacheprovider
```

节点 `test_last_nine_settings_recheck_access_after_observed_database_wait`。仅依赖原隔离数据库/Redis、原迁移、`test_hs02_sessions.accounts`、`rbac_client.patch_role`、`test_training_write_access.wait_for_holder`（只观测函数，不执行培训夹具）及其公共配置。新私有夹具没有权限/身份模拟，不安装旧样本适配。

当前 `PREPARED_NOT_RUN`，没有新增漏洞或通过结论。本机只做静态AST/差异检查，不构建、不运行测试或服务，不操作服务器/Safari及冻结来源。后续53项角色/业务阶段检查独立提交、独立结果，不与本次26项混算。
