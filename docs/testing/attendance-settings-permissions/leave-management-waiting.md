# HR请假、假别和额度：23项真实等待检查准备

本批依据根 `012033a` 的实际路由和业务服务，只新增 `apps/api/tests/test_leave_management_waiting_access.py` 及本说明。状态 `PREPARED_NOT_RUN`，没有本轮服务器结果；静态疑点不写成已确认漏洞。不改 `attendance_schedule.py`、共用身份检查、已有测试或三个基础样本夹具，与另一任务的加班规则检查分别安排。

## 范围与分支

覆盖8个写函数、9个实际变化分支，每个各正常和等待期间撤回对应维护权限，共18项；其中5个人员操作再加等待期间将全公司改为仅本人，共23项。

| API函数 | 测试operation | 实际等待位置 | 正常结果 |
| --- | --- | --- | --- |
| `create_leave` | `create_leave` | 已有目标员工事假额度FOR UPDATE | 新增HR手工请假/可信手工额度记录/影响记录，已用由1到2天，201 |
| `update_leave_status` | `cancel_leave` | 同一已有事假额度FOR UPDATE，释放时等待 | 原HR手工单撤销、占用释放、已用1到0天、新增影响记录，200 |
| `create_leave_type` | `create_type` | 原考勤来源事务锁 | 独立假别完整新增，201 |
| `update_leave_type` | `update_type` | 已有独立假别行，实际UPDATE等待 | 名称、计薪标记和备注明确改变，200 |
| `delete_leave_type` | `delete_unused_type` | 已有未引用假别行，实际DELETE等待 | 只删除该独立假别，200 |
| 同一删除函数 | `disable_referenced_type` | 原personal假别行，实际UPDATE等待 | 已有HR手工引用，只停用、保留原假别及两张单，200 |
| `confirm_quota_review` | `review` | 既有独立假别额度，refresh FOR UPDATE | HR明确核定历史占用1天，新增核对记录、已用0到1天，200 |
| `grant_leave_quotas` | `grant` | 批次后一个员工的既有额度行 | 两位员工额度10到12天，保留使用/预占，200 |
| `calculate_annual_quota` | `annual` | 批次后一个员工的既有司龄假别额度行 | 三名在职员工2到5天，来源改为tenure，200 |

人员范围5项是 `create_leave`、`cancel_leave`、`review`、`grant`、`annual`；经办为员工0，业务目标明确为员工1或员工1/2，年假计算明确含另外两名员工。各项进入请求时真实角色为全公司，观察到真实等待后由正常管理员改为self；不能拿一开始就越界的404代替等待保护。假别目录没有现成员工范围口径，本批不新增限制。

所有撤权预期原Cookie401，相关业务全字段快照完全不变；正常对照必须保存上述真实变化，不能用幂等分支或已是目标状态的行充数。功能撤回只移除该操作实际检查的 `leave:write` 或 `attendance:write`，保留其它许可，确保拒绝不是碰巧缺少另一无关许可。

## 合法来源与初始守卫

直接使用 `test_hs02_sessions.accounts`：该夹具创建两个账号、两个角色及其关联，不创建Employee，不复用培训/工资等业务夹具。测试创建两个部门、三名员工（员工0/1在A，员工2在B），正常关联经办账号到员工0。普通经办真实登录、有Cookie且确认不是super；没有Principal、权限、审批结果或签名mock。

班次、前一天及当天/次日排班、假别、额度和两张HR手工事假均通过正常管理员API产生。一天9:00—18:00、12:00—13:00休息，净480分钟，手工请假540—1080分钟折为整天；前一天也有排班。新增事假使用下一天，避免和已有单重叠。所有普通手工单都由系统产生LeaveUsage及AttendanceChange，没有直接ORM伪造approved记录、审批实例或可信来源。

`LeaveItem` 只允许8个固定假别key，不能给代录传独立自定义key。因此使用迁移seed `personal`，先确认它启用、工作日整天、没有额外证明/人员/期限限制，留存全字段；通过正常HR代录形成引用。只有“有引用删除”把它作为本次修改目标，正常应停用。结束仅恢复这1条seed的所有原字段和时间戳，并核对完整原业务快照恢复；不改key白名单，不删除重建seed，不拿其他固定假别代替。

其余新增、修改、无引用删除、旧额度核对及司龄计算使用唯一前缀假别。历史核定是HR正常填写“已核实历史占用为一天”，没有伪造历史请假；原记录清单为空时也须明确保存依据。司龄档位为0年起5天，员工真实合成入职日为2024-01-01，原额度2天，正常计算应变为5天，不能用无变化结果当对照。

年假计算会遍历所有在职员工及启用的tenure假别，所以准备前必须确认隔离初始没有其它在职员工或tenure假别；准备后再次确认允许员工集合恰为本夹具三人、司龄假别恰为本夹具一份。accounts本身没有额外员工ID需要加入。若服务器有原在职/司龄来源，报告准备限制，不停用、删除、改薪或修改它们凑数。

## 快照、等待及整批回撤

全表逐字段快照35类相关模型：员工、部门、班次/排班、打卡、假别、请假/额度/核对/使用记录、AttendanceChange、日报月报、审批模板/版本/节点/实例/日志/抄送/生效凭据、薪资档案/方案/项目、工资任务/明细/项目/调整/税台账/工资条及年度计划/采用/待扣/收回记录。角色与User是本次正常登录/撤权预期变化，不混入业务保持断言。

正常只允许目标完整变化，逐字段构造预期；新增手工单核对完整申报、480分钟、1天、年度分配、对应LeaveUsage/AttendanceChange、额度和唯一来源关联，其它原记录全部保持。额度核对还检查经办、旧token、原证据和新金额。批量发放/自动计算特意锁后一个目标额度，前面可能已经flush未提交；撤权仍要求整批零变化。相关审批、日报、旧工资若已有内容逐字段保持；若这些表原为空，只能证明没有新增/改写，不称真实审批或工资结算验收。

等待由独立事务取得真实来源锁或现有行FOR UPDATE，再通过原 `wait_for_holder` 的 `pg_blocking_pids` 确认本次请求被该事务阻塞，之后才发正常管理员角色修改；没有观察到实际等待就报准备失败。没有维护表锁、人工业务阶段hook、sleep代替阻塞或身份模拟。管理员撤权30秒不能完成时，释放持有事务、收齐真实请求并报告准备限制，不称漏洞。所有持有事务最终回滚。

输出 `LEAVE_MANAGEMENT_DATABASE_WAIT`，仅操作、等待类别、收权类型、HTTP状态及业务快照是否保持；不输出原员工、工资、口令、Cookie或字段内容。正常对照本来会变化，因此快照未完全相同并非失败，须看明确允许的目标变化是否逐字段一致。

## 服务器安排

独立挂载新测试，依赖原 `accounts`、`rbac_client.patch_role`、`test_training_write_access.wait_for_holder`（只观测函数，不启培训业务夹具）、公共配置、PostgreSQL/Redis及原迁移。主任务在本批8个路由未修改的服务器镜像上执行：

| 文件 | SHA-256（新测试或根012033a依赖） |
| --- | --- |
| `test_leave_management_waiting_access.py` | `4215cca7cf22c72b59d6aff46971e79fe4e7de324bbd9561732448e1576038ed` |
| `test_hs02_sessions.py` | `84e9b27f05556cd59f4465323db4a0977a26a56b2fa64c63eb5d435a2594680c` |
| `rbac_client.py` | `42f778a2720ee0fe101722011be32b7413d3fa07046d229fa8ab14ababd30f23` |
| `test_training_write_access.py` | `2e0901214094a822043e755f7a04a0599dd6a1af13512c0f71432bb4c1278b21` |

```text
python -m pytest /app/tests/test_leave_management_waiting_access.py -q -s -p no:cacheprovider
```

节点 `test_leave_management_rechecks_after_real_database_wait`，23项，9个正常、9个撤功能、5个缩self。生产修复须等真实基线；当前没有本批通过/漏洞结论，不合并既有审批、工资或前批设置数量。本机只做静态AST/差异检查，不运行测试、构建、服务或数据库连接；不操作服务器、Safari或冻结R11/623来源。
