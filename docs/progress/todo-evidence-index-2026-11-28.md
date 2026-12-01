# 待办与交付记录对照

2026-12-01接续（核对基准 `f470a4c`）：年薪、逐月原工资核对、跨年考勤和逐行/字段权限的分版证据已补到[原需求矩阵第6节](../requirements/traceability-matrix.md)，下方历史版本文字继续保留。本轮不新增测试、正式发布、Safari或公司验收结论；原47项和 `PARTIAL` 范围保持。

2026-11-29最新：正式已发布计件R9、0050，后台各2191/网页633、Safari合成闭环和正式双账号只读、资料保护及恢复清理完成，见[正式交付](../operations/piecework-payroll-2026-11-29.md)。下一批角色显示设置R2仅基础各59及独立迁移保护通过，工资、社保等实际隐藏与网页仍未接入，见[显示方案](../design/field-visibility-permissions-2026-11-29.md)。原两项显示反例未关闭。47项及原工作包保持，以下旧“当前接续”保留为历史。

2026-11-29当前接续：正式为统一核定与设置范围R5、0049，见[正式记录](../operations/settings-reference-scope-2026-11-29.md)。计件R5后台完整各2191及最终网页R9专项32通过，Safari合成录入、CSV、他人审核、零值、过期锁定拒绝、新工资锁定发放及本人中文明细通过，旧资料保留。R9完整仍在服务器继续，尚未正式部署，见[计件接入](../operations/piecework-payroll-2026-11-29.md)。下方早期“当前版本”属于历史，不代表正式现状；47个待办编号和原工作包保持。

整理日期：2026-11-28。以[统一待办清单](project-todo.md)的47个编号为准，编号不变。本表方便找到代码、已有检查记录和下一步，不能代替业务验收。

原工作包及完成条件见[接手开发计划](../planning/takeover-development-plan-2026-10-28.md)；必交付范围和明确排除项见[项目主计划](../project-master-plan.md)。各项原工作包编号仍在统一待办表中保留，不重新编号，也不把可选扩展直接写成已确定的公司制度。

“已有记录”可能是此前的专项检查，只对记录中写明的版本、数据和场景有效。存在代码或测试文件，均不代表本项已完成。本轮候选与正式发布分开记，测试在服务器运行；本地Safari只访问服务器。缺少真实资料或公司规则的事项继续保留，不填假定的通过日期。

## 页面、权限和资料核对

| 待办 | 从哪里继续 | 已有记录与尚缺内容 |
|---|---|---|
| UX-01 | [页面](../../apps/web/src/pages)、[共用组件](../../apps/web/src/components) | 文字已分批修订；新增个税页面继续按HR能看懂的语言复查，并收集实际使用反馈。 |
| DOC-01 | [主计划](../project-master-plan.md)、[接手计划](../planning/takeover-development-plan-2026-10-28.md)、本表 | 已把47个待办关联到继续处理的入口；原始需求逐条追溯、最终验收意见仍须补齐，不能把索引写成整项完成。本轮按原FR补具体证据与状态，见[矩阵第6节](../requirements/traceability-matrix.md)。 |
| SEC-01 | [角色权限](../../apps/api/app/api/rbac.py)、[人员范围](../../apps/api/app/services/employee_access.py)、[页面权限](../../apps/web/src/utils/role-access.ts) | [角色体系交付](../operations/role-system-2026-11-27.md)和[配置说明](../operations/role-permissions-guide.md)；另发现公司级考勤入口前端缺人员范围能力，部门经办可能见到服务端会拒绝的按钮，须随统一锁定表单补齐并清理角色范围变化后的旧核对，不能只靠接口拒绝。真实使用验收仍未完成。 |
| SEC-02 | [改密页面](../../apps/web/src/pages/ChangePasswordPage.tsx)、[登录接口](../../apps/api/app/api/auth.py) | [登录保护记录](../operations/hs02-login-security-completion-2026-10-29.md)为 `PASS / LIMITED-SCOPE`，接口改密、浏览器旧登录失效和新口令登录已有记录，但完整浏览器改密表单提交仍 `NOT VERIFIED`。按用户授权由助手用专用测试账号统一Safari补实际操作，不再要求用户亲自输入或提交，不在文档记录口令。 |
| SEC-03 | [外部导入](../../apps/api/app/services/attendance_import.py) | [外部导入检查](../operations/hs03-external-import-2026-10-29.md)；仍缺指定外部系统、批准使用的测试资料及双侧对账。 |
| SEC-04 | [工资锁定](../../apps/api/app/api/payroll.py)、[独立事务测试](../../apps/api/tests/test_payroll_transactions.py) | [本轮事务记录](../operations/payroll-transactions-2026-11-28.md)；旧镜像记录保留；R5同一镜像完整两模式各2162，另做独立并发各7项、6次真实等待及失败回滚通过，见[本版证据](../testing/settings-reference-scope/r5/payroll-concurrency-verification.json)。工资全业务及规模验收另列。 |
| SEC-05 | [发布脚本](../../infra/scripts/deploy.sh)、[登录接口](../../apps/api/app/api/auth.py) | 历史凭据失效及服务器访问方式需有实际证据；文档和报告不保存口令。本轮未更改正式认证方式。 |

## 考勤、申请与额度

| 待办 | 从哪里继续 | 已有记录与尚缺内容 |
|---|---|---|
| ATT-01 | [考勤计算](../../apps/api/app/api/scheduling.py)、[期间锁定](../../apps/api/app/services/attendance_locks.py) | [统一锁定设计](../design/attendance-final-closing-2026-11-29.md)：结账即锁定，不另建入口或记录。[按人跳过保护](../operations/attendance-lock-skip-2026-11-29.md)已部署并完成完整及Safari检查；[缺卡接入进展](../operations/attendance-closing-integration-2026-11-29.md)已补原锁定确认保存、有原因解锁、日月报员工及工资引用，最新服务器专项两配置各322、网页79通过。仍须接同一表单、实际工资扣款和方案门槛、独立事务、完整及Safari；[专项报告](../testing/attendance-closing-consumers/verification.json)明确未完成范围，不能当作ATT-01完成。 |
| REQ-01 | [申请填写检查](../../apps/api/app/services/request_contract.py)、[员工申请页面](../../apps/web/src/pages/PortalPage.tsx) | 逐类核对其余七类申请的必填内容、申请人、重提与重复提交，不能以通用表单存在代替完成。 |
| LEAVE-01 | [请假额度](../../apps/api/app/services/leave_quota.py)、[请假计额](../../apps/api/app/services/leave_charge.py) | 普通额度和跨年已有分批证据；证明材料、适用人员、到期和特殊来源仍需明确并接入。 |
| LEAVE-02 | [请假对账](../../apps/api/app/services/leave_reconciliation.py) | 历史已用额度须由HR依据原申请核对；合成数据正确不能证明正式余额正确。 |
| FLOW-01 | [审批运行](../../apps/api/app/services/approval_runtime.py)、[会签判定](../../apps/api/app/services/approval_quorum.py) | 原引擎已有实现与测试；需逐项核对公司对会签、退回、空审批人和负责人的规则，再补实际场景。 |
| SHIFT-01 | [班次定义](../../apps/api/app/services/shift_definition.py) | 固定、休息和跨夜班已有支持；弹性、不定时及可选打卡须先明确本期范围与工时规则。 |
| RULE-01 | [考勤能力说明](../../apps/api/app/services/attendance_capabilities.py)、[规则版本](../../apps/api/app/services/rule_versions.py) | 继续逐项对应设置与实际计算；尚未接入的参数不可因页面可保存就称为生效。 |
| PUNCH-01 | [考勤设置](../../apps/api/app/api/attendance_settings.py)、[打卡来源](../../apps/api/app/services/punch_import.py) | 地点、网络和拍照限制须有真实采集和核验入口；CSV导入检查不能替代，手机App和硬件协议仍按原排除范围。 |
| OT-01 | [加班计算](../../apps/api/app/services/overtime_engine.py)、[已批时段](../../apps/api/app/services/overtime_intervals.py) | [审批交集计时](../operations/overtime-approved-interval-2026-11-02.md)已有；其余时长方式和跨天归属另补，不能扩大原通过范围。 |
| OT-02 | [加班执行](../../apps/api/app/services/overtime_execution.py)、[工资输入](../../apps/api/app/services/payroll_inputs.py) | 工资、调休能否并用及比例、结转时间待明确；现行默认倍率不因此自动改变。 |
| OT-03 | [周期加班上限](../../apps/api/app/services/overtime_cap.py) | [完整周期上限](../operations/overtime-cap-enforcement-2026-11-16.md)已有；周、月等其他控制仍须分别核对。 |
| MAKEUP-01 | [补卡批准生效](../../apps/api/app/services/makeup_completion.py)、[选卡](../../apps/api/app/services/punch_selection.py) | [补卡事务记录](../operations/makeup-transactions-2026-11-06.md)等专项已有；公司真实组合、设备补报和完整工资链路仍待验收。 |
| OUT-01 | [公出出勤方案](../../apps/api/app/services/public_attendance_execution.py)、[逐日处理](../../apps/api/app/services/public_attendance_result.py) | [公出出勤交付](../operations/public-attendance-2026-11-29.md)已接日报、异常、月报、员工端及工资；继续跨月跨年、多人及真实业务验收。 |
| OUT-02 | [逐用途选卡](../../apps/api/app/services/public_attendance_day.py)、[来源核对](../../apps/api/app/services/public_attendance_context.py) | 服务器已核对跨夜、需打卡交集、休息班与相邻排班保护；原生跨夜、多人、跨月跨年和业务样本仍待补。 |
| OUT-03 | [公出出勤方案](../../apps/api/app/services/public_attendance_execution.py)、[覆盖合并](../../apps/api/app/services/public_attendance_intervals.py) | 新出勤用途已支持两类并存且不重复计时，Safari跨日合成链路已补；旧单列互斥保留，需继续多人和请假豁免组合验收。 |
| EXEMPT-01 | [豁免处理结果](../../apps/api/app/services/exempt_attendance_result.py)、[工资输入](../../apps/api/app/services/payroll_inputs.py) | [豁免工资交付](../operations/exempt-payroll-2026-11-28.md)已接处理后出勤，保留申请额度与旧工资；继续真实业务验收，不沿用早期“未接入”的状态。 |
| SCHED-01 | [排班入口](../../apps/api/app/api/attendance_schedule.py) | 已有重叠、期限、周及周期预警；排班审批和强制上限须明确待批、驳回等行为。 |
| CAL-01 | [日历限制](../../apps/api/app/services/schedule_calendar.py) | [日历限制交付](../operations/schedule-calendar-restriction-2026-11-12.md)不包含自动节假日同步或自动排班，后两项仍待范围确认。 |
| PERIOD-01 | [期间锁定](../../apps/api/app/api/attendance_locks.py)、[月报](../../apps/web/src/pages/AttendanceReportPage.tsx) | 已能锁定明确人员和日期；非自然月报表与工资周期另做，不能把锁定期间当作已实现的工资周期。 |
| PERIOD-02 | [期间锁定](../../apps/api/app/services/attendance_locks.py)、[员工中心](../../apps/web/src/pages/PortalPage.tsx) | 自动锁定、员工确认、主动通知仍缺明确期限、通知方式及失败处理。 |
| HOURS-01 | [考勤设置](../../apps/api/app/api/attendance_settings.py) | 综合工时设置不等于结算台账；跨周期、超欠、挂账、迟到资料及重复结算仍须落实。 |
| COMP-01 | [请假额度](../../apps/api/app/services/leave_quota.py)、[加班执行](../../apps/api/app/services/overtime_execution.py) | 普通请假额度不能代替加班转调休台账；转入比例、可用期、释放和到期规则待明确。 |

## 工资及其他业务

| 待办 | 从哪里继续 | 已有记录与尚缺内容 |
|---|---|---|
| PAY-01 | [工资参数基数](../../apps/api/app/services/payroll_basis.py)、[工资公式](../../apps/api/app/services/payroll_calc.py) | 21.75基数已有核对；允许修改的参数、发布版本及加班补偿来源仍须补齐。 |
| PAY-02 | [工资入口](../../apps/api/app/api/payroll.py)、[个税接入](../../apps/api/app/services/payroll_tax_settlement.py) | [本轮修复记录](../design/payroll-tax-pipeline-2026-11-28.md)包含已复现问题、失败和候选；计件实际录入、他人审核与工资接入见[本批记录](../operations/piecework-payroll-2026-11-29.md)，原需求对应主计划W5及接手计划H3-02。完整工资形式及真实业务人工对账仍未完成。 |
| PAY-03 | [请假生效](../../apps/api/app/services/approval_completion.py)、[考勤依据](../../apps/api/app/services/attendance_freshness.py)、[工资入口](../../apps/api/app/api/payroll.py) | 继续串起申请、额度、日报、月报、工资锁定和本人查看；公出与豁免工资已有独立交付，最新缺卡核定候选补工资引用、未核定缺卡拒绝锁定和解锁旧试算失效。尚未完成旷工扣款的实际工资接口、方案间接引用及避免重复扣款检查，不能用引用聚合通过替代金额验收。 |
| PAY-04 | [员工工资条](../../apps/web/src/pages/PortalPage.tsx) | 2026-11-28隔离Safari已回读非零个税及中文说明，接口他人工资404；新候选最终检查、正式双账号只读和交付封存仍进行中。 |
| BIZ-01 | [审批完成处理](../../apps/api/app/services/approval_completion.py)、[人事变动](../../apps/api/app/services/hr_lifecycle.py) | 转正、调动、离职、合同、调薪、参保及培训报名须按类型核对生效时间、未来生效和重复执行，不能以审批状态“通过”代替业务已更新。 |
| BIZ-02 | [人事](../../apps/api/app/api/hr.py)、[社保福利](../../apps/api/app/api/insurance.py)、[员工中心](../../apps/web/src/pages/PortalPage.tsx) | 按原始必交付需求继续逐条核对附件、导出、档案、合同、福利等；本表入口索引不替代原需求验收。本轮已确认FR-HR-02及关联合同/员工端的附件仍缺：`Contract.file_url` 只是字段，未有受控上传/回取及本人合同附件。工资原件不能替代，详见[矩阵第6.1节](../requirements/traceability-matrix.md)。 |

## 运维、规模和最终验收

| 待办 | 从哪里继续 | 已有记录与尚缺内容 |
|---|---|---|
| OPS-01 | [发布脚本](../../infra/scripts/deploy.sh)、[镜像核对](../../infra/scripts/audit-image.py) | [发布记录](../operations/deployment-release-2026-10-28.md)等历史保留；构建、迁移、健康失败及回退仍需隔离演练。 |
| OPS-02 | [服务编排](../../infra/docker-compose.yml)、[人事变动](../../apps/api/app/services/hr_lifecycle.py) | 不能把已声明的依赖当作定时任务已运行；需明确任务、频率、接收人、失败查询和重试，再验证单一调度。 |
| OPS-03 | [服务器测试脚本](../../infra/scripts/run-tests.sh)、[镜像核对](../../infra/scripts/audit-image.py) | 当前按版本构建并留证；持续自动运行、依赖锁定和归档完整性仍需补齐。用户已明确新候选同步GitHub并保留可回退记录。 |
| OPS-04 | [发布脚本](../../infra/scripts/deploy.sh)、[运行基线](../design/runtime-and-delivery-baseline.md) | 备份文件存在不等于恢复成功；须明确恢复目标、保存期和隔离目标，再实际恢复对账。 |
| UAT-01 | [统一待办](project-todo.md)、各业务交付记录 | 需获准使用的脱敏业务资料与负责人；合成测试不能替代。 |
| UAT-02 | [主计划测试目标](../project-master-plan.md)、[服务器编排](../../infra/docker-compose.yml) | 200人浏览器、5000人月算薪、10万行导入及响应目标分别验证，记录资源、时间窗口和达标标准；专项通过数不代替性能。 |
| UAT-03 | [HR页面](../../apps/web/src/pages)、[员工中心](../../apps/web/src/pages/PortalPage.tsx) | 需窄屏、表单和错误恢复检查，代表性用户与常用设备仍待明确；桌面Safari不等于手机验收。 |
| UAT-04 | [主计划验收门槛](../project-master-plan.md)、[统一待办](project-todo.md) | 每项必交付需求有实现和证据或明确排除，并由用户作最终验收；代理不能自行认定公司已验收。 |
| TRAIN-01 | [考试生成](../../apps/api/app/services/exam_generator.py)、[培训接口](../../apps/api/app/api/training.py) | [培训改进计划](w14-training-benchmark-plan.md)；及格线、补考、成绩查看仍待范围和规则确认。 |
| TRAIN-02 | [培训接口](../../apps/api/app/api/training.py)、[培训页面](../../apps/web/src/pages/TrainingPage.tsx) | 学习进度、签到、课件和证书属待确认扩展；基础课程存在不表示这些已完成。 |
| TRAIN-03 | [培训接口](../../apps/api/app/api/training.py) | 看板和绩效联动需统计定义、来源和范围；不能先创造公司考核制度。 |
| EXT-01 | [人事变动](../../apps/api/app/services/hr_lifecycle.py)、[考勤设置](../../apps/api/app/api/attendance_settings.py) | 借调和员工端考勤设置先核对原需求与公司使用场景，保留待确认状态。 |

## 本轮版本与剩余工作

- 正式系统仍为角色体系R7、迁移0046；本表未宣称个税新候选已正式发布。
- `c72eb35`：个税接入及期间选择修复；`a61daae`：月份显示修复；`7d8021f`：年度与旧累计补验；`a21ad20`：按薪资项计税标记计算及HR选项。均已同步GitHub，服务器按各轮独立目录留原件。
- 最新候选R8仍在服务器验证。此前通过、失败、中止及脚本自身错误均分别保留；不把运行中的测试写成通过。
- 明确确认的结账、公出并入出勤和豁免工资规则继续开发；历史213份待重算日报保持原样，不为测试改写正式资料。


## 2026-11-28正式发布后的接续点

工资个税组合版本已发布，详见[交付记录](../operations/payroll-tax-pipeline-2026-11-28.md)。API R11两模式各1894、前端R10加明确测试等待修正完整覆盖54文件450项，Safari合成实操及正式双账号只读完成。正式原99表仅迁移标记变化，新个税资料未创建，213条待更新考勤保留。OPS-04已补99表662行真实隔离恢复及清理，公司恢复目标和保存期仍待确认；OPS-01补9种个税回退保护，完整失败演练仍待补。47项整体仍在推进，先处理薪资编辑编码显示，再接已确认的豁免工资、外出出差出勤和最终结账。

## 2026-12-01原需求证据补充入口

| 原需求/待办 | 具体证据 | 当前边界 |
|---|---|---|
| FR-PAY-03/07/09/10；PAY-02、DOC-01 | [本系统读取R26](../testing/parallel-checks/20261201-r1/opening-read-r26/verification.json)、[历史存储R28](../testing/parallel-checks/20261201-r1/opening-history-r28/verification.json)、[保存与回读R33](../testing/parallel-checks/20261201-r1/opening-review-r33/verification.json)、[逐月核对网页](../testing/salary-profiles/opening-reviews-web/server-result.json) | 各自两设置93/53/92及网页73是不同版本/组件，不相加。原核对接口 `payroll_integration:false`，不表示来源已自动采用发薪；公司逐月完整性、外部原件采用及实际对账未完成。 |
| FR-ATT-03/04/05/06、FR-PAY-08；公出与豁免组合 | [跨月/跨年组合](../testing/attendance-cross-period/year-end-public/verification.json) | 原R34镜像和707来源保持，两设置各4项；只覆盖报告中的组合，不等于全部考勤或跨年工资验收。 |
| FR-SYS-01/02/03；SEC-01 | [R20真实角色读取](../testing/parallel-checks/20261201-r1/read-r20/api-targeted-verification.json)、[R38行与字段条件](../testing/salary-profiles/original-file-scope/row-verification.json) | R20各177中含67项角色读取；R38各86仅为范围和读取服务。原件HR上传/下载实际角色操作不能据此写通过，统一Safari和全系统同版证据另补。 |
| FR-HR-02/04、FR-SYS-05；BIZ-02 | [组织人事R6](../testing/parallel-checks/20261201-r1/org-r6/api-targeted-verification.json)、[当前人事代码](../../apps/api/app/api/hr.py)、[本人合同接口](../../apps/api/app/api/employee.py) | 基础人事和合同局部有证，附件原样保管、回取和本人权限仍未接入。不是新增可选扩展，不能拿工资文件保管抵消此原需求。 |
| FR-TRN-02、FR-WF-02；BIZ-01关联 | [最后名额复验](../testing/parallel-checks/20261201-r1/training-capacity-r2/verification.json)及[首轮失败保留](../testing/parallel-checks/20261201-r1/training-capacity-r32/failure-summary.json) | 直接自报/代报名额保护已有两设置各22项；不能因此称培训审批通过后自动报名、未来生效及所有异常分支已完成。 |

上述原FR均保留 `PARTIAL`、最终用户验收 `NOT VERIFIED`，不变更旧报告中的 `PASS`、失败、准备错误和运行版本。更多边界和待补步骤见原需求矩阵第6节；没有本次服务器、浏览器或公司验收的新结果。

### SEC-02旧要求的历史留存

原行“真实浏览器改密的最后输入和提交需用户亲自完成，不能用接口结果替代。”是过时安排，原文在此保留。用户已授权助手自行测试，不再把用户输入作为前置条件。保留的是“真实浏览器表单操作不能由接口结果冒充”的验证要求，不是要求用户亲自操作；本次未把仍未验证的表单提交改成通过。
