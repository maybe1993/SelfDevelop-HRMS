# 保存入口权限：原清单逐项跟踪

本表冻结于 `efef10fa8ac226489c3a5fd4f8e8f7e3150467a7`。只阅读代码、原公开报告和主任务确认的服务器终态，并整理文档；没有改应用或测试，没有运行本地或服务器检查。后续代码及新结果另补，不反写本快照。

当前能确认的是：原 37 个待验保存入口和 6 个账号角色入口，都已在候选代码中找到保存认证复核。这个数字表示代码覆盖，**不表示 43 项检查通过，更不是项目完成率**。最新同版完整检查、统一 Safari、正式发布及公司业务对账仍未完成。

## 保留原查缺清单

原检查基于 `ae16fe153428ad90834746a7e11593b09f09690e`，原件由 `e398d35` 收入整合分支。原 153 个数据库业务／认证保存路由，以及 171 个 POST／PUT／PATCH／DELETE 枚举均保留，不把历史统计重写成新版本。原 139 个直接提交函数包括 137 个路由和 2 个助手；16 个间接提交路由另计。助手抽取后，139 不再代表当前直接提交函数数量。

本次静态比较原 171 个“方法＋完整路径”，当前集合没有增加或减少。原 99 个已另行处理入口和 9 个已有保护入口，只保留其原专项和出处；公共登录修复不会自动给这些入口补上一份新通过结果。原 18 个预览／校验／Redis 退出和 2 个独立认证边界仍分别保留。

| 保留原件 | SHA-256 |
| --- | --- |
| [full-api-write-static-inventory-20261201.json](full-api-write-static-inventory-20261201.json) | `8d1e1b07960fa5d60fee58302469d267e7348fd58af5cd3ca944064b9a0e361d` |
| [full-api-write-static-review-20261201.md](full-api-write-static-review-20261201.md) | `0ad2b73d5a6bc2bfc6c45507c5c9ffef193431aa1bc8c59a2896fc5aee54ed38` |

## 已取得的原服务器结果

下面是各组各自的实际结果，不能拼成一次完整运行。失败表示失效请求仍返回 200／201 并改变业务资料；这些原失败不被修复候选抹去。普通业务闸、目标表维护等待和经办账号等待分别记录。

| 组别 | 原运行结果 | 修复候选 | 目前还缺什么 |
| --- | --- | --- | --- |
| 公出和豁免版本10入口 | `22156`：10正常通过、10撤功能失败、0准备错误 | `bb547ff` | 新候选原20项及停止／重复6项，待安排最终同版复验 |
| 排班限制和预警10入口 | `28073`：10正常通过、10撤功能失败、0准备错误 | `14dbca0` | 原20项与重复启停新对照，待新候选复验 |
| 归属、期间锁定、节假日5入口 | 业务闸24项：6正常通过、18权限失败；维护事务占表另2项：1正常通过、1权限失败 | `343817e` | R16尚无整组终态；两种等待不得混称 |
| 计件和个税4入口 | 15项：4正常通过、11权限失败、0准备错误 | `4a1e33c` | R17尚无整组终态；原已采用计件、工资及税费保持要求不变 |
| 员工申请、审批、撤回3入口 | R2六项：3正常通过、3退出后仍保存失败、0准备错误 | `c27873e` | R17尚无整组终态；R1依赖缺失准备错误另存 |
| 催办、重提、自报名、交卷4入口 | `58870`：4正常通过、4退出后仍保存失败、0准备错误 | `c3e4c9c` | 新候选服务器复验尚无结果 |
| 浏览器导入1入口 | `53330`：1正常通过、4权限／范围／停号／退出失败、0准备错误 | `24f5067` | 新候选服务器复验尚无结果 |
| 账号角色6入口 | 原4项：2正常通过、1退出失败、1改密准备断言错误；纠正准备后另跑的角色行改密单项仍失败 | `5f3a65a`、`e3ff218` | 不能把原4项写成2正常2业务失败；其余5入口不能称已各自复现；R16待终态 |

原627镜像及来源均未因上述基线而改写。R21本地公开原件已由主任务准备归档，尚未随文档提交；公出、排班、核心、浏览器和员工4项的 R22公开摘要／证据正在整理。本表只引用已确认作业号及已有代码说明，未取得本地路径处在JSON保留 `null`，不猜目录或份数。

## 原37项及账号角色6项逐条对应

下表“正常／失败”只列该入口在原基线中的对照数量；所有行的修复后运行状态目前仍是 `unknown`。账号角色只有修改角色入口有这里新增的退出和改密实证，另五条显示“单项未独立复现”。方法、路径和函数保留原样，便于继续查找。

| 方法与完整路径 | 函数 | 原正常／权限失败 | 候选提交 |
| --- | --- | --- | --- |
| `POST /api/v1/attendance/import/punches` | `attendance.py:import_punches` | 1／4 | `24f5067` |
| `POST /api/v1/attendance/settings/period-locks` | `attendance_locks.py:create` | 1／3 | `343817e` |
| `POST /api/v1/attendance/settings/period-locks/{lock_id}/unlock` | `attendance_locks.py:unlock` | 1／3 | `343817e` |
| `POST /api/v1/attendance/holidays` | `attendance_schedule.py:upsert_holidays` | 1／3 | `343817e` |
| `POST /api/v1/attendance/settings/day-policies` | `day_policies.py:save` | 2／4 | `343817e` |
| `POST /api/v1/attendance/settings/day-policies/{version_id}/{kind}` | `day_policies.py:action` | 2／6 | `343817e` |
| `POST /api/v1/my/requests` | `employee.py:create_request` | 1／1 | `c27873e` |
| `POST /api/v1/my/todo/{node_id}/act` | `employee.py:act_on_todo` | 1／1 | `c27873e` |
| `POST /api/v1/my/requests/{instance_id}/withdraw` | `employee.py:withdraw_request` | 1／1 | `c27873e` |
| `POST /api/v1/my/requests/{instance_id}/urge` | `employee.py:urge_request` | 1／1 | `c3e4c9c` |
| `POST /api/v1/my/requests/{instance_id}/resubmit` | `employee.py:resubmit_request` | 1／1 | `c3e4c9c` |
| `POST /api/v1/my/training/catalog/{plan_id}/self-enroll` | `employee.py:self_enroll` | 1／1 | `c3e4c9c` |
| `POST /api/v1/my/training/catalog/{plan_id}/exam/submit` | `employee.py:submit_my_exam` | 1／1 | `c3e4c9c` |
| `POST /api/v1/attendance/exempt-execution` | `exempt_execution.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/exempt-execution/{version_id}/actions` | `exempt_execution.py:action` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/exempt-review-versions` | `exempt_versions.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/outing-execution` | `outing_execution.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/outing-execution/{version_id}/actions` | `outing_execution.py:action` | 1／1 | `bb547ff` |
| `POST /api/v1/payroll/tax/policies` | `payroll_tax.py:create_policy` | 1／2 | `4a1e33c` |
| `POST /api/v1/payroll/tax/inputs` | `payroll_tax.py:create_input` | 1／3 | `4a1e33c` |
| `POST /api/v1/payroll/piecework/batches` | `piecework.py:create_batch` | 1／3 | `4a1e33c` |
| `POST /api/v1/payroll/piecework/versions/{version_id}/review` | `piecework.py:review_version` | 1／3 | `4a1e33c` |
| `POST /api/v1/attendance/public-attendance` | `public_attendance.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/public-attendance/{version_id}/actions` | `public_attendance.py:action` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/public-outing-rule-versions` | `public_outing_versions.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/rbac/roles` | `rbac.py:create_role` | 单项未独立复现 | `5f3a65a` |
| `PATCH /api/v1/rbac/roles/{role_id}` | `rbac.py:update_role` | 原4项与改密单项分开 | `5f3a65a` |
| `POST /api/v1/rbac/roles/{role_id}/permissions` | `rbac.py:grant_role_permissions` | 单项未独立复现 | `5f3a65a` |
| `POST /api/v1/rbac/users` | `rbac.py:create_user` | 单项未独立复现 | `5f3a65a` |
| `PATCH /api/v1/rbac/users/{user_id}` | `rbac.py:update_user` | 单项未独立复现 | `5f3a65a` |
| `POST /api/v1/rbac/users/match-employees` | `rbac.py:match_employee_accounts` | 单项未独立复现 | `5f3a65a` |
| `POST /api/v1/attendance/settings/calendar-restriction-versions` | `schedule_calendar.py:create` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/calendar-restriction-versions/{version_id}/action` | `schedule_calendar.py:action` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/edit-window-versions` | `schedule_edit.py:create` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/edit-window-versions/{version_id}/action` | `schedule_edit.py:action` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/overlap-versions` | `schedule_overlap.py:create` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/overlap-versions/{version_id}/action` | `schedule_overlap.py:action` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/period-warning-versions` | `schedule_period.py:create` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/period-warning-versions/{version_id}/action` | `schedule_period.py:action` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/weekly-warning-versions` | `schedule_week.py:create` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/settings/weekly-warning-versions/{version_id}/action` | `schedule_week.py:action` | 1／1 | `14dbca0` |
| `POST /api/v1/attendance/trip-execution` | `trip_execution.py:create` | 1／1 | `bb547ff` |
| `POST /api/v1/attendance/trip-execution/{version_id}/actions` | `trip_execution.py:action` | 1／1 | `bb547ff` |

归属版本动作入口包含启用和停止两个动作；正常2／失败6来自两组业务闸对照。归属新建的正常2／失败4另包含单独的维护事务占表对照。个税全局政策不新增员工范围限制，故该项是正常1／失败2，其他计件和个税输入各正常1／失败3。

## 提前成功返回和间接提交补查

本次重新沿原16条间接提交关系查到当前助手，不只搜索API里的 `commit`。浏览器导入现在通过明确的 `before_commit` 回调，在服务实际写入后核对完整原员工集合；重复批次回读也经过回调。设备HMAC通道仍是独立边界，不借浏览器模拟检查宣布通过。

已逐条检查原写入函数中的多处成功返回：请假类型删除／停用、加班规则启用、加班规则版本／执行版本、计件批次及审核、个税重复输入、员工新建重试与自报名、工资方案发布／锁定／工资条发放和本人确认、年度登记及事件重试、班次启用、重算整批排除等。它们在当前源中能够追到对应认证助手，或沿用原已取锁并复核登录的路径；这只是静态调用核对，不增加运行通过数。原年度类已有锁和相关真实等待用例仍按原清单出处保留，不为其机械追加反序锁。

另有两处提前成功返回需单独核对：

- `hr.py:888 terminate_contract`：合同已经解除时直接返回“此前已解除”，没有走正常修改分支末端认证。
- `training.py:482 publish_plan`：计划已经发布、关闭或完成时直接返回“此前已发布”，没有走正常修改分支末端认证。

这两个分支自身没有提交业务修改，不能称为新增保存漏洞，也不能据此宣称泄露已发生。下一步可分别准备真实Cookie正常重复操作；另由维护事务占用目标表，确认实际SELECT等待后退出／收权，再核查响应。这是数据库维护等待，不冒充普通业务行锁或写入变化。真实GET、列表、金额隐藏等读取边界另记，不塞入这份保存入口数量。

既有管理员终止实例先锁Instance再取考勤来源闸，与员工审批／撤回先取来源闸再锁Instance的顺序差异，仍是独立静态待验；没有真实复现，不在本表写成死锁已发生或权限漏洞。

## 公共登录等待与目前服务器范围

`59563` 在 R15原633来源镜像额外挂载4项真实登录对照：薪资档案和年度计划各1正常通过、1退出后仍保存失败，合计2正常／2失败，无准备错误。等经办账号行前Cookie已401、Redis已无原登录，而账号版本和绑定不变；原函数仍使用等锁之前读取的登录资料。`b6c13ba` 已在取得原User锁后再次读取Redis并核对，原锁顺序及真实User返回保持。该4项是既有入口的横向检查，**不增加API数量，也不使原99／9项全部通过**；新核心复验在R17，尚无整组终态。

| 版本范围 | 最新确认 | 边界 |
| --- | --- | --- |
| R13：631来源、31文件 | 两种设置各579项通过，已终态0 | 只属于R13；[原报告目录](../parallel-checks/20261201-r1/leave-overtime-r13/) |
| Web623同一构建 | 80文件740项通过，已终态；10文件101＋70文件639 | 仅补生成公开报告，没有重跑；[原报告目录](../parallel-checks/20261201-r1/copy-web-r11-full/) |
| R15：633来源、54文件，`34397` | 第一设置896项已过，第二设置尚无整组终态 | 工资整合自己的候选，不替代后续改动 |
| R16：644来源、27文件，`23921` | 第一设置334项已过，第二设置尚无整组终态 | 账号角色及归属／锁定相关候选 |
| R17：648来源、25文件，`36023` | 构建和来源核对通过，专项尚无整组终态 | 公共登录、计件／个税及此前员工申请相关候选 |

这些进行中作业由主任务继续取得终态；本次没有轮询、重开或停止服务器作业。`efef10f` 包含后来新合入的修复，不能借较早R15／R16／R17的通过项称其同版完整已通过。

## 接下来收口

1. 取得上述正在运行的实际终态，保留失败及运行设置；对新公出、排班、浏览器和员工候选统一安排真实Cookie复验，缺少结果继续填 `unknown`。
2. 新旧纯模拟检查只在精确路径及明确身份的测试工具内衔接；Portal始终使用真实账号登录，不允许生产接受私有标记或假身份。真实Cookie、过期登录、跨路径和未知身份边界不得被模拟通过替代。
3. 最终合并版本进行完整服务器检查及考勤组合；统一安排Safari管理员、E002，直属上级场景再加emp01；最后处理发布前保护、正式双账号只读及公司工资对账。
4. 项目原47项编号和范围不变，`H2-04 PARTIAL` 保留；不由43入口、单项通过数或文档归档数量计算完成率。

逐条机器记录、当前函数位置、认证调用、语法树摘要和25份来源指纹见 [full-api-write-followup-20261201.json](full-api-write-followup-20261201.json)。它不覆盖原153／171清单。


## 2026-12-01 后续接续：原版终态已收齐，R17准备限制和R18另行记录

本段依据主任务最新确认和原公开摘要，补在历史记录之后。前文“仍在运行”或 `unknown` 保留为当时快照；以下是新的接续，不覆盖原报告、原失败或原来源。本次文档工作基于 `6423bbe6af17d369cb8bee55816036ee5f818fae`，没有改应用、测试，也没有执行服务器或Safari操作。

| 范围 | 已确认实际结果 | 适用边界 |
| --- | --- | --- |
| R13，631来源、31文件 | 两种设置各579项通过，终态0 | 只属于其自身专项；[原报告](../parallel-checks/20261201-r1/leave-overtime-r13/api-targeted-verification.json) |
| R16，644来源、27文件 | 两种设置各334项通过，终态0 | 只属于账号角色、归属／期间锁定等该版专项；[原报告](../parallel-checks/20261201-r1/rbac-day-r16/api-targeted-verification.json) |
| 旧WebR11，623来源 | 同一构建完整80文件740项通过，原测试退出0 | 主任务只恢复原作业缺失的报告后半段，没有重跑测试；[原报告](../parallel-checks/20261201-r1/copy-web-r11-full/web-full-verification.json) |
| R15，633来源、54文件 | 两种设置各896项通过，终态0 | 是R15自己的整合专项，不是最新代码的完整结果；公开原件链接待补，不猜路径 |
| R17，648来源、25文件 | 第一设置272通过、3失败、0ERROR，实际退出1；另一设置未执行 | 三项均为管理员改角色30秒未完成，未到批次最终业务断言；[原摘要](../parallel-checks/20261201-r1/auth-piece-portal-r17/failure-summary.json) |

R17三项分别是计件批次等待期间撤功能、隐藏金额、缩小范围，均停在 `test_piecework_tax_waiting_access.py:314` 的改权准备核对。0ERROR是pytest的分类，不等于没有准备限制；不能写成三项新越权、整组通过或仍在运行。原648来源、R17实际镜像及日志指纹 `9a8e557a02ee5983bf4cf88bd3f5e07642ceaf1b7858b92a3031e4e35c42b7e2` 保持。

原R17上的R1诊断已确认相关真实等待链，但取消外层任务（`outertask.cancel`）没有使角色数据库事务回滚。主任务随后精确处理隔离环境的相关连接后才完成收尾。这里必须保留“需要主负责人介入处理”的限制，**不能称自动清理通过**，也不能把取消后的批次结果解释成已成功撤权后的权限结论。诊断只直接覆盖所选permission等待链，不扩成另外两项各自完成的实证。

修复 `2850f42` 已合：调整角色保存时受影响账号的取锁方式，当前经办仍直接取得完整账号锁并严格核对登录，不通过减少认证检查解决等待。新的同账号真实正常／退出两项保护 `6e5a821` 已合；`6423bbe` 只将原版专用诊断放到独立目录，常规回归不再要求旧等待链继续存在。详见[取锁范围说明](rbac-affected-user-lock-review-20261201.md)和[同账号检查准备](rbac-piecework-same-actor-regression-20261201.md)。这些提交均为候选，原R17三项断言不删改。

新R18已冻结为 `6423bbe`、657份来源，后台关键5文件预计每种设置40项，网页7文件也刚启动。**当前没有这两路的结果**；预计项数不是实际通过数，不补猜构建或运行终态，也不把R13／R15／R16或旧WebR11拼作R18结果。

原37个待验入口和6个账号角色入口已有生产修复候选，仍不等于43入口运行全部通过。原47项编号、范围和 `H2-04 PARTIAL` 保持；最新同版完整、统一Safari、发布保护、正式双账号只读及公司业务对账继续。没有本地项目服务，本段只整理接续记录。

### 原静态快照保持

前文43行、原 `efef10f` 来源指纹和逐项 `unknown` 属于其原冻结快照；本次只追加接续，不将历史字段原地改成新结果。JSON新增 `subsequent_updates` 对应本段，原字段和原37／6划分保持。原ae16的153／171两份清单及其指纹不改，原99和9入口仍只沿用原证据。R16通过也只对应其自身来源，不能替后来 `2850f42` 或R18给全部入口升级为通过。
