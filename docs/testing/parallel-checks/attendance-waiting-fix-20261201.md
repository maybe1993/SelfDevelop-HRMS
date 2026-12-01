# 排班、重算和月报保存：等待期间收权的修复准备

## 未修改应用的实际结果

主任务报告服务器 `99626` 已终态，原 `945` 镜像及 602 份来源前后保持：七项正常对照全部通过；十四项等待中收回功能或缩为仅本人的反例全部失败，返回均为 `200`，业务资料实际改变。正常对照的逐字段核对，包括另一人手工 137 分钟的已锁定哨兵，均通过，未发现准备错误。pytest 退出 `1`，收集报告退出 `0`；后者不能当作应用通过。原日志 SHA-256：`77a8ff6e48ce71eebb00c3724803c427d6caedef1de8f46ac72192654061ab41`。原 21 项文件 SHA-256：`f9f71f01910edfda4c54a3e3e07a61c373ce60258c7cbd5f71ab0c0f5feb7622`，本批不修改。

## 最小应用修改

只修改 `attendance_schedule.py` 的 `assign_schedule`、`cycle_schedule`、`clear_schedule`、`generate_monthly_report`，以及 `scheduling.py` 的 `recalculate`。新增两个仅本模块使用的辅助函数，所有原算法及期间保护、锁定员工整人跳过、批量原子保存、来源及计算依据校验均保留。

顺序为原输入闸门及业务记录等待、全部批量 SQL 和相关写入完成、最后 `flush`，再无条件锁定并复核当前登录。复核通过后刷新经办所属员工的当前部门，重新检查目标员工范围，最后只提交。角色配置已变化时旧登录应返回 `401`，同一请求此前所有写入由异常统一回滚。不把检查仅放在输入闸门后，避免遗漏后续员工行锁或数据库写入等待；没有空请求绕过、固定账号和共享认证修改。

手工排班核对原请求的员工，循环排班核对全部所选员工；清空核对删除前的目标员工，并在明确指定单人时保留对该人的检查，即使本次实际没有可删除行。月报核对本次已选定的完整目标集合。

日报重算在排除锁定员工前保存原目标集合，最终也复核该集合，避免返回当前已无权查看的跳过明细。全部员工都已锁定、提前返回“没有重算”的分支同样做最后复核。不会为了加入登录检查重新计算已锁定员工。

先完成业务 SQL 等待，再锁账号并只读检查范围，不先锁账号再去等本次员工或输入记录。正常保存与拒绝时的逐字段结果，仍由原 21 项真实登录检查重验。

## 旧模拟身份检查衔接清单

现有 `test_hs01_scope.sample` 明确替换 `get_current_principal`，其客户端经 `expanded`、`basis`、各规则夹具及 `preview_sample` 供以下旧计算、范围和方案测试使用：

- `test_attendance_freshness`、`test_attendance_inputs`、`test_attendance_locks`、`test_attendance_cross_period_batch`、`test_attendance_closing_consumers`、`test_day_assignment`、`test_hs01_extension`、`test_leave_work_minutes`。
- `test_schedule_calendar`、`test_schedule_edit_more`、`test_schedule_edit_window`、`test_schedule_overlap`、`test_schedule_overtime_rest`、`test_schedule_period`、`test_schedule_week`、`test_shift_definition`、`test_shift_schedule_warnings`。
- `test_exempt_execution`、`test_outing_execution`、`test_trip_execution`、`test_public_attendance_execution`、`test_public_exempt_cross_month`、`test_public_dual_exempt_cross_month`；`test_public_exempt_real_login` 仅其前期可信资料准备沿用该模拟客户端，真实 Cookie 回读阶段不属于模拟。
- `test_makeup_completion` 中采用模拟审批夹具的计算准备。

这些旧身份检查需要在明确的模拟 HTTP 调用周围局部衔接新增的本模块登录复核，不能用全局替换共享认证来通过，也不能修改已经冻结的测试业务断言。衔接方案单独协调和提交，本应用修复提交尚未加入测试替代。

`test_attendance_waiting_access` 使用真实 `accounts`、`training_writer`，不安装模拟身份衔接。`concurrent_basis`、`concurrent_requests`、工资和计件等真实账号夹具也继续实际登录，不得因它们调用相同考勤接口而替换登录检查。旧 `e2e_acceptance_w9.py` 是一次性历史脚本，本轮不修改、不运行，不当作当前权限验收。

目前只完成静态修复准备，未在本地运行测试、构建、服务、数据库或 Safari。等待服务器用原 21 项验证新候选，再检查旧计算及权限回归。班次设置、其他考勤设置和管理端撤销等仍在后续清单，不以本批代表全部权限完成。

## 严格的旧模拟客户端衔接

另行新增 `tests/trusted_attendance_client.py`，只安装到 `test_hs01_scope.sample` 创建的客户端。仅接受上述五个精确 HTTP 方法及路径，并同时要求当前 `get_current_principal` 仍是 sample 原来的同一个闭包函数、请求带本次随机私有标记且该标记仍存活、标记绑定的方法及路径与当前请求完全相同。查询参数不扩大可用端点。

每个请求独立登记标记，在单请求 `finally` 注销；客户端关闭也清空标记。模块内分发函数在夹具结束时恢复，两个并发模拟请求不会互相还原覆盖，不串行化请求。任何其他请求，包括同时运行的真实 Cookie 请求、已删除或替换身份闭包的请求、没有标记、方法或路径不符、复用失活标记的请求，都交给从认证核心导入的真正原函数。不会把其他临时模拟函数当作原认证；生产应用和共享认证不识别这些测试标记。

新增四项边界检查，覆盖并发独立标记、结束及异常后的失活、未标记的并发请求、存活标记换方法或路径、删除或替换原身份闭包。它们只验证测试衔接边界，不冒充真实 Cookie 认证证明；原 21 项和真实 Cookie 公出本人回读仍必须在服务器回归。

静态核对另发现 `requests_sample.set_scope`、`completion` 会替换原身份闭包。严格衔接不会认可它们的新函数，故这些链的模拟准备需要后续单独处理，不能自动视为已兼容：公出、出差、部分补卡及冻结跨月组合都可能经该链。当前未改这些基础夹具、未修改冻结组合业务断言，也没有放宽到“只要存在任何身份替代就允许”。上述长清单是旧调用范围，不是衔接全部完成的清单。

## 已知闭包显式登记补充

保留上述严格单闭包版本 `d5aafce`。后续仅按明确协调，新增 `register_trusted_override(client, override)`：原 sample、`requests_sample.set_scope`、`completion` 各在创建其身份闭包附近，明确登记该客户端所属夹具创建的那个函数。后两者的原范围、用户编号、动态 `actor` 构造和全部业务断言不改，只把原 lambda 命名后原样赋值并登记。不存在扫描任意当前身份、自动接受未知 lambda 或为真实客户端安装适配的行为。

每个旧客户端只持有本夹具明确登记的函数集合，当前身份必须与其中一项是同一个函数对象；仍须同时满足五个精确方法及路径、本次活跃私有标记及其端点绑定。未知替换函数、移除身份替代、未标记请求、失活或错端点标记均继续委托真正的原认证。两个并发模拟请求独立登记和注销标记，不增加串行锁。客户端关闭清空标记及已登记函数，夹具结束恢复模块原函数。

边界检查由四项增为五项：保留未知函数替换必须拒绝，另检查明确登记的第二个函数只有带本次活跃标记时才可通过；同一时间没有标记的请求仍须真实认证拒绝，请求结束后旧标记也失效。只有测试衔接文件及上述三个基础夹具新增登记，原 21 项和全部冻结业务组合文件不改。当前仍只完成静态核对，服务器真实认证回归和旧组合整组结果另计。
