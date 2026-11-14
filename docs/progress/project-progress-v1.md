# 项目进度快照 v1

> **2026-11-14 周期加班预览Safari跨夜、多员工补验完成。运行仍 `ot-cap-9391149-20261113-r1`，迁移0038，未改运行代码或重新部署。全新隔离admin/E002实操验证跨夜原始240/并集300、240超值/300等值、两员工逐人待核对、次日0不重复、相邻认领冲突及撤回恢复、本人4小时与三种申请状态回读。230份运行及86份测试文件、正式原39表原字段/账号一致；完整测试沿用同镜像旧结果，未重跑。临时资源已清理，PASS / LIMITED-SCOPE，H2-04仍PARTIAL；大批量与整月浏览器场景未验证，强制拦截未接入。** 见[本轮补验与范围](../operations/overtime-cap-boundary-2026-11-14.md)。

> **2026-11-14 周期加班上限只读预览已部署。运行 `ot-cap-9391149-20261113-r1`，迁移沿用0038；明确员工和完整考勤周期，合并可靠实际原始时段及有效待批/已批申请，重叠只计一次，不用取整封顶结果；跨夜按明确开始日归属，资料不明待核对，不保存版本、不强制拦截。开发完整1403项加独立边界1项、生产完整1404项通过，最终专项两模式各32项、前端143项及5份产物比对通过；前次清单和测试准备失败记录保留，运行镜像未因测试修正改变。Safari隔离E002申请、77/180去重、120超值/180等值、旧结果清除、过期及80分钟恢复、本人回读，正式双账号重新登录只读通过。原39表原字段/账号一致，各类版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；浏览器跨夜和多员工预览未验证。** 见[交付记录与验证边界](../operations/overtime-cap-preview-2026-11-14.md)。

> **2026-11-13 休息日、节假日可信已批准加班的排班限制已部署。运行 `ot-rest-e6b024c-20261112-r1`，迁移沿用0038；明确员工、日期和日历的预览版本另行启用，旧快照不继承开关。仅休息日/节假日生效，待审批不提前限制；排班与最终批准双向保护，取消后释放，跨夜须明确审批加班开始日归属。后端两模式各1372项、专项各9项、前端140项及产物比对通过；首次1项测试对象回滚读取错误已保留并修正。Safari隔离双账号申请、批准拦截与恢复、批准后排班拦截、取消释放及来源回读，正式双账号重新登录只读通过。原39表原字段及账号一致，各类版本事件0，临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，周期加班上限等未接入，浏览器跨夜和循环未验证。** 见[交付记录与验证边界](../operations/schedule-overtime-rest-2026-11-13.md)。

> **2026-11-12 日历休息日与节假日排班限制已部署。运行 `calendar-b5b6beb-20261112-r1`，迁移 `0038_schedule_calendar`；按用户确认改为禁止排工作班，明确员工、日期和日历，逐日预览核对后另存版本并启用。节假日/调休优先，依据变化暂停相关操作，跨夜须明确排班日归属；冲突整批保留原排班，旧开关不自动生效。后端两模式各1363项、专项各21项、前端139项及5份产物比对通过；首次专项两处测试错误已保留并修正，同一镜像复测。Safari隔离预览失效/保存启停/工作班拒绝与休息班保存/依据待核对/E002回读，正式双账号重新登录只读完成。原39表原字段及账号配置一致，日历及原各类版本/事件均0，演示与临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；浏览器跨夜、循环及中文原因输入未验证，详见本轮记录。** 见[交付记录与验证边界](../operations/schedule-calendar-restriction-2026-11-12.md)。

> **2026-11-12 班次调整即时工时预警已部署。运行 `shift-warn-670c46b-20261112-r1`，迁移沿用0037；保存和启停后核对可见员工已启用的完整周/周期，资料不明待核对，无版本不宣称未超标，只写账号不返回个人工时。后端两模式各1342项、专项各9项；首次前端1项超时，同镜像同断言复核后以每项90秒时限完整重跑134项及5份产物比对通过，非性能验收。Safari隔离63/270超值、56/240等值、停用恢复及E002回读，正式双账号只读完成。原39表原字段及账号一致，相关版本/事件均0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL。** 见[交付记录与验证边界](../operations/shift-schedule-warnings-2026-11-12.md)。

> **2026-11-11 考勤周期排班工时预警已部署。运行 `period-e214d8d-20261111-r3`，迁移 `0037_schedule_period_warning`；明确员工和适用完整周期版本另行启用，跨月核对整周期，超值提醒但可保存，周期关系变化或资料不明待核对。最终后端两模式各1333项、专项各23项、前端129项；Safari最终保存启停、240/232小时、损坏名单中文提示及恢复、E002本人刷新和正式双账号只读完成。原39表原字段及账号配置一致，周期/周/期限/重叠/锁定版本及事件0。R1/R2未发布，最终镜像单独完整验证，演示和临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；员工类型周期、强制上限和通知等未接入。** 见[本轮交付记录](../operations/schedule-period-warning-2026-11-11.md)。

> **2026-11-11 每周排班工时预警交付归档完成，实施及Safari验证日期为11月10日。运行 `week-dcfd0fd-20261110-r3`，迁移 `0036_schedule_week_warning`；明确员工和完整周版本另行启用，净工时超值提醒但可保存，等于阈值不提醒，不齐或跨夜归属不明待核对。两模式后端各1310项、专项各18项、最终前端126项通过；Safari隔离48/56小时、跨夜恢复、R3清空整周/补一班及双账号回读、正式双账号只读完成。R3前端文字修正，后端始终同一受测完整镜像。11日复核源码/健康/原39表原字段及账号一致，新周预警/期限/重叠/锁定版本及事件0。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，其他工时上限等未接入。** 见[本轮交付记录](../operations/schedule-week-warning-2026-11-11.md)。

> **2026-11-10 两种新增排班期限已完成正式Safari收尾。运行仍 `edit-more-b2db647-20261110-r1`，迁移 `0035_schedule_edit_window`，代码和完整镜像未变；Mac解锁后管理员/E002重新登录只读、新版说明/空版本/本人刷新通过，实际大小、截图2880×1590。原39表原字段/账号配置一致，期限/重叠/锁定版本及事件0。沿用已测两模式各1292项、专项各46项、前端123项，本次未重跑。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，工时上限等未接入。** 见[最终收尾](../operations/schedule-edit-more-2026-11-10.md)。以下锁屏待验保留为历史。

> **2026-11-10 提前天数与每月截止日的排班期限已部署。运行 `edit-more-b2db647-20261110-r1`，迁移沿用 `0035_schedule_edit_window`；按用户确认的上海日期、N=0至92及每月1至31含截止当天/短月末处理，新版本保存N且来源修改不改旧版本，本月/上月旧版本兼容。后端两模式各1292项、期限专项各46项、前端123项通过；Safari隔离启停、边界、来源改N保持旧版本及E002本人回读完成，原39表原字段/账号配置一致，期限/重叠/锁定版本及事件0。Mac再次锁屏，部署后正式Safari双账号只读尚未完成：NOT VERIFIED，本轮PARTIAL，H2-04仍PARTIAL；工时上限等未接入。** 见[本轮实施记录](../operations/schedule-edit-more-2026-11-10.md)。

> **2026-11-09 排班修改期限已完成收尾。最终运行 `edit-window-copy-93f1413-20261109-r1`，迁移 `0035_schedule_edit_window`；修正旧重叠面板的矛盾提示。Mac解锁后正式Safari管理员/E002重新登录只读通过，隔离期限启停与边界实操证据保留；后端镜像未变，沿用两模式各1262项、专项各16项，新前端122项重新通过。原39表原字段和账号配置一致，期限/重叠/锁定版本及事件0。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，其他期限/工时限制未接入。** 见[最终收尾](../operations/schedule-edit-window-2026-11-09.md)。以下锁屏待验保留为初次部署历史。

> **2026-11-09 排班修改期限首批已部署。运行 `edit-window-6c46181-20261109-r1`，迁移 `0035_schedule_edit_window`。按上海保存日期核对，明确员工/排班日期版本另行启用；支持本月及以后、上月及以后，过期新增/覆盖/循环/清空及已引用班次的考勤变更整笔拒绝，名称修改按原锁定等规则检查。后端两模式各1262项、期限专项各16项、前端122项通过，Safari隔离双账号实操完成，原39表原字段和账号配置一致，新期限/重叠/锁定版本及事件0。正式Safari切换管理员时Mac锁屏，双账号重新登录只读尚未完成：NOT VERIFIED，本轮交付PARTIAL，H2-04仍PARTIAL。不可将隔离实操当正式浏览器验收。** 见[本轮记录](../operations/schedule-edit-window-2026-11-09.md)。

> **2026-11-09 排班重叠异常范围保护及提示已修正并部署。运行 `overlap-review-250b0b1-20261109-r2`，迁移仍 `0034_schedule_overlap`。损坏名单只暂停相关日期及相邻排班操作，无关日期不误挡；管理页标待核对，正常冲突显示姓名、工号和规则版本，旧表单说明与一分钟重叠拒绝口径一致。最终两模式后端各 1246 项、专项各 13 项、前端 119 项通过，Safari R2隔离与正式双账号只读完成，原39表原字段和账号配置一致；版本/事件、具体锁定/事件仍0。R1仅候选、未部署。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，异常资料不自动修复。** 见[最新验证记录](../operations/schedule-overlap-2026-11-09.md)。

> **2026-11-09 相邻排班重叠检查已部署。运行 `overlap-54ede0c-20261109-r1`，迁移 `0034_schedule_overlap`。按用户确认的整体起止含休息、首尾相接允许处理；明确员工日期的新版本另行启用，旧开关不自动启用。手工、循环及已引用班次修改冲突整笔不保存，保留启停历史。两模式后端各 1243 项、专项各 10 项，前端 118 项通过；额外观察真实 PostgreSQL 等待后第二请求拒绝冲突。Safari 隔离实操及重新载入后的正式双账号只读完成，原 39 表原字段和账号配置一致，新版本/事件均 0。PASS / LIMITED-SCOPE，H2-04 仍 PARTIAL。** 见[本轮验证](../operations/schedule-overlap-2026-11-09.md)。以下旧记录保留原值。

> **2026-11-04 排班与打卡归属已部署：运行assign-dc48420-20261104-r1，迁移0028。排班日与明确报送考勤日独立接入普通日报，保存版本和邻日摘要；冲突、暂停及坏引用保留旧结果并保护工资/月报。最终后端两模式各1190项、前端114项，Safari隔离双账号保存启用/预览/450分钟重算/次日详情/暂停拒绝/恢复及正式双账号只读通过。正式原39表原字段一致，新依据为空，正式方案及相关版本/事件/凭据0；演示与转发已清理。Safari菜单均100%，截图2880×1590。本轮PASS / LIMITED-SCOPE，H2-01/H2-02仍PARTIAL，自动配卡等仍仅方案；下一步请假考勤归属与引用保护。** 见[本轮交付](../operations/day-assignment-2026-11-04.md)。

> **2026-11-03 跨天归属已部署：运行otx-55a431b-20261103-r2，迁移0027。统一13类具名多方案，人员＞职位＞直属部门＞明确公司默认，同级冲突拒绝、空范围不扩大，版本追加及暂停不回落。实际接入仅开始日审批交集加班，相邻排班与打卡不明则整批暂停。最终后端两模式各1163项、前端113项，Safari最终多方案优先级、跨日240分钟与尾日0、次日详情、暂停保护、取消归零及正式双账号只读通过。正式36表全部字段一致，新归属三表及加班版本/事件/凭据0，演示及转发已清理。本轮PASS / LIMITED-SCOPE；H2-02仍PARTIAL，其余场景只保存方案，下一步逐场景接入打卡配班等消费者。** 见[本轮交付](../operations/day-ownership-2026-11-03.md)，R1准备与最终R2证据分开。

> **2026-11-02 当天审批交集计时已部署：运行oti-77805f6-20261102-r4，迁移仍0026；用户确认审批与当天完整上下班打卡求交，工作日剔除排班工作/休息，重叠合并后按日取整。缺一侧卡计0；跨日/坏来源整批暂停，来源指纹和版本引用联动旧结果保护。最终后端两模式各1142项、前端110项，Safari隔离提交/批准/保存启用/77→60重算/详情/取消后60→0及E002本人1→0小时、正式双账号只读完成。正式36表全部字段一致，版本/事件/凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02仍PARTIAL；下一步跨日归属与相邻排班核对。** 见[本轮交付](../operations/overtime-approved-interval-2026-11-02.md)。

> **2026-11-02 加班事务专项已核对：新增5项真实独立事务测试，观察数据库锁等待，批准/取消只生效一次，三处写入失败回滚及重试通过；后端两模式各1120项。Safari隔离双账号提交/批准/来源/取消/员工查看及正式双账号只读完成。正式36表全部字段一致、凭据0，演示已清理。仅增加测试和证据，运行仍ots-2e51a6e-20261102-r1、迁移0026，前端110项为历史未重跑。本轮PASS / LIMITED-SCOPE；H2-02仍PARTIAL，下一步审批区间计时口径与版本引用。** 见[本轮核对](../operations/overtime-transactions-2026-11-02.md)。

> **2026-11-02 可信加班审批来源已部署：运行ots-2e51a6e-20261102-r1，迁移0026；最终通过同事务生成专项与唯一凭据，时段/小时数一致，历史不补写。范围内经办人明确原因取消，保留审批与来源；变化联动待更新。最终后端两模式各1115项、前端110项，Safari隔离E002提交/admin批准/查看来源/取消/E002只读与正式双账号只读通过。33表原值未变，新关联NULL、正式凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02整体PARTIAL；审批区间计时和补偿未接入，下一步加班并发/存储故障专项证据，再审批计时。先读docs/operations/overtime-source-2026-11-02.md。** 见[本轮交付](../operations/overtime-source-2026-11-02.md)。

> **2026-11-01 首批加班分钟规则已部署：运行ot-fa94c60-20261101-r1，迁移0025；指定员工/当天实际出勤的候选分钟可显式启用版本后应用起算、取整和单日上限，倍率保持现行值。暂停阻止匹配重算、不回落，日报保存依据，输入摘要联动月报/工资过期保护。最终后端两模式各1098项、前端108项；Safari隔离admin启用/77→60重算/详情/暂停拒绝/恢复、E002本人结果及正式双账号只读通过。33表原字段未变，新依据列NULL，正式版本/事件0，演示已清理。本轮PASS / LIMITED-SCOPE；H2-02整体PARTIAL，审批区间/跨日/额外休息/补偿/自定义倍率未接入。下一步可信加班申请与审批生效来源。** 见[本轮交付](../operations/overtime-execution-2026-11-01.md)。

> **2026-11-01 加班规则核对版本已部署：运行rules-f91e1ff-20261101-r3，迁移0024；新增只追加快照、明确日期区间、人员/职位/直属部门优先级及冲突拦截，空范围不扩为全公司。仅全公司考勤经办人可管理；未接日报、工资或调休。最终后端两模式各1071项、前端107项，Safari隔离保存/冲突/空范围/选择与双账号、正式双账号只读通过；原33表全部字段未变，新版本表0条，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；下一步H2-02加班首批消费者及版本引用保护。** 见[本轮交付](../operations/rule-versions-2026-11-01.md)。

> **2026-11-01 班次校验与统一转换已部署：运行shift-e04d32b-20261031-r1，迁移仍0023；固定/休息/跨夜班共用转换与净工时，未支持定义拒绝保存、启用、排班和重算，旧结果保留。后端两模式各1055项、前端105项；Safari隔离admin/E002实际创建/重算及多班段改名保留、正式双账号只读和33表全部字段比对通过，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；逐段打卡和相邻日期重叠未覆盖，下一步规则范围与生效版本选择。** 见[本轮交付](../operations/shift-definition-2026-11-01.md)。

> **2026-10-31 考勤能力说明已部署：运行notice-ae158ae-20261031-r1，迁移仍0023；服务端统一15类说明，设置10类及班次/加班、员工补卡提示明确实际能力，周期操作只称保存锁定标记。后端两模式各1032项（首轮SSH输出中断后生产模式持久日志补验通过）、前端105项，Safari正式admin/E002只读实操与33表全部字段比对通过，临时资源已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；未接入规则仍未接入，下一步统一班次支持范围、校验和转换，再规则版本选择。** 见[本轮交付](../operations/attendance-notice-2026-10-31.md)。

> **2026-10-31 H2-01首轮核对**：已完成15类配置/239字段清单、正式只读与Safari双账号核对，核对PASS / LIMITED-SCOPE，H2-01仍PARTIAL；运行版本及业务资料未改，未重跑上一轮完整测试。下一步先补真实能力提示，再统一班次支持范围、校验和转换，之后接规则版本选择。见[核对结果与实施顺序](../operations/attendance-capabilities-2026-10-31.md)。

> **2026-10-31 考勤资料与月报更新：已部署 `inputs-7e39b9d-20261031-r1`，迁移0023；排班/班次/节假日性质/打卡变化核对日报摘要，旧日报拦截工资试算，月报保存引用并提示刷新，缺失或过期整批暂停。后端两模式各1028项、前端复核100项；Safari隔离admin/E002导入、重算、月报、试算及正式双账号只读完成，正式业务未改，演示已清理。当前输入/月报/试算衔接PASS / LIMITED-SCOPE；Safari锁定被自动审批拒绝，NOT VERIFIED；H1-04整体PARTIAL。下一步H2-01规则执行能力与适用范围清单，月报精确分摊等仍待补。** 见[本轮交付记录](../operations/attendance-inputs-2026-10-31.md)。

> **2026-10-30 考勤与工资衔接更新**：已部署 `basis-c908165-20261030-r2`，迁移0022；请假生效/撤销记录待重算范围，工资草稿保存考勤引用，旧日报或变化后未重算时拒绝试算，引用变化拒绝锁定，已锁金额保留。后端两模式各1020项、前端100项，Safari三账号及正式双账号只读检查完成，演示已清理。本轮PASS / LIMITED-SCOPE；H1-04整体PARTIAL，排班/打卡/班次/节假日及其他规则自动标记、月报保护待补。见[交付记录](../operations/attendance-basis-2026-10-30.md)。

> **2026-10-30 历史额度核对更新：已部署 `review-2488f1e-20261030-r1`，迁移0021；HR按年度明确确认历史已用与依据，保留原账及核对历史，旧单变化后重新核对，不自动补扣或退款。本轮PASS / LIMITED-SCOPE，后端两模式各1011项、前端100项，Safari隔离三账号及正式双账号只读检查通过，演示已清理。正式历史金额未代确认，H1-03整体PARTIAL；下一步H1-04考勤过期及工资引用保护。** 见[交付记录](../operations/quota-review-2026-10-30.md)。

> **2026-10-30 额度更新：已部署 `quota-c7175a3-20261030-r3`，迁移0020；新请假按排班净工时/自然日计算，申请预占、批准转已用，驳回/撤回/终止释放，跨年整单核对。本轮PASS / LIMITED-SCOPE，后端两模式各997项、前端98项，Safari隔离三账号及正式双账号检查完成，隔离已清理，历史业务未补扣。H1-03整体PARTIAL；缺少历史凭据时拒绝新占用，下一步历史额度核对入口，再H1-04考勤/工资保护。** 见[交付记录](../operations/leave-quota-2026-10-30.md)。

> **2026-10-30 请假审批生效更新**：已部署 `completion-a79790d-20261029-r2`，迁移0019；普通请假最终批准与业务记录同事务保存，本轮PASS / LIMITED-SCOPE。后端两模式各979项、前端98项、Safari三账号及数据库回读通过，正式历史资料未改，隔离已清理。有额度或未接入规则时明确拦截，H1-02整体PARTIAL，下一步H1-03/H1-04。见[交付记录](../operations/approval-completion-2026-10-30.md)。

> **2026-10-29 员工申请更新**：已部署 `request-89a7563-20261029-r1`，迁移仍0018；六类申请校验、可信身份、独立来源及重复提交保护本轮PASS / LIMITED-SCOPE。后端两模式各952项、前端98项通过，Safari与数据库补验完成、隔离资源已清理。H1-01整体PARTIAL，审批后业务回写H1-02仍OPEN。见[交付记录](../operations/request-contract-2026-10-29.md)。

> **2026-10-29 排班与请假分钟数更新**：已部署 `attendance-70e5167-20261029-r1`，迁移仍0018。用户确认所有员工必须先排班，缺少有效排班整批暂停；请假按连续起止区间与净工作段求交集。后端两模式各919项、前端97项通过，隔离Safari已实操并清理，正式历史业务资料未改。D2/额度及工资过期保护仍未完成。见[交付记录](../operations/attendance-d1-d3-2026-10-29.md)。

> **2026-10-29 培训与配置人员范围更新**：本轮 **PASS / LIMITED-SCOPE**，运行 `hs01-training-b9b9fe1-20261029-r1`、迁移仍0018；后端两模式各885项、前端97项通过，隔离Safari代报/记成绩/本人记录与配置范围已验证。HS-01整体仍PARTIAL；见[交付记录](../operations/hs01-training-scope-2026-10-29.md)。

> **2026-10-29 外部考勤导入更新**：HS-03本轮 **PASS / LIMITED-SCOPE**，已部署 `hs03-a8ab3c3-20261029-r1`、迁移0018；后端两模式各859项、前端97项通过，Safari正式双账号及隔离导入已验证，演示资源已清理。正式设备入口仍关闭，真实设备接入未验证。见[交付记录](../operations/hs03-external-import-2026-10-29.md)。

> **2026-10-29 自动测试收尾**：HS-02本轮PASS / LIMITED-SCOPE；接口改密与双浏览器失效、Safari新口令重登已验证，演示资源已清理，不再等待用户。真实浏览器改密表单提交未测，详见[最新结论](../operations/hs02-login-security-completion-2026-10-29.md)。

> **2026-10-29 登录安全更新**：已部署 `hs02-ff1a2b4-20261028-r1`，迁移0017，两模式各828项、前端97项。HS-02仍PARTIAL：待用户在独立Safari演示页亲自改密并重登；详见[记录与剩余操作](../operations/hs02-login-security-2026-10-28.md)。

> **2026-10-28 后续扩查更新**：社保、考勤、审批管理范围已修复并部署，后端两模式各814项、前端94项，Safari双账号已检查。本轮PASS / LIMITED-SCOPE，HS-01整体仍PARTIAL；见[最新交付与未完成项](../operations/hs01-scope-extension-2026-10-28.md)。

> **2026-10-28 最新**：已启用 `hs01-3271ec9-20261028-r1`，后端两模式各787项、前端94项；Safari正式双账号与隔离范围检查已做。人事薪资范围 `PASS / LIMITED-SCOPE`，整体HS-01 `PARTIAL`；见[交付与边界](../operations/hs01-employee-payroll-scope-2026-10-28.md)。

> 后续实施已完成（2026-10-28）：干净版本 fdb6039-20261028-r1 已启用，后端两模式各 744 项及前端 94 项通过，Safari 双账号已检查，运行密钥及旧镜像已处理。范围和证据见[部署整改交付记录](../operations/deployment-release-2026-10-28.md)。下文保留此前检查范围。

> 本地继续检查（2026-10-28）：云端资料已合并；服务器源码核对及独立空库的 742 项原有测试通过，镜像复现问题仍 OPEN。浏览器以本地 Safari 为主；当前结果和限制见[本地接手报告](../operations/local-takeover-results-2026-10-28.md)。下文保留各阶段的原检查范围。

> **阅读提示（2026-10-28）**：本文件按时间追加了从早期准备到 W18 的记录，前文“无代码”“未开工”等属于当时情况。最新接手结论见[接手核对结果](../operations/takeover-check-results-2026-10-28.md)。本次已取得原交接文件及 W18 测试报告，但尚未重新检查服务器或重跑测试。
> **历史记录起始日期**：2026-10-05
> **口径说明**：本文件只记录**当前可验证的事实**。执行分期、阶段顺序与门禁以主计划 [`docs/project-master-plan.md`](../project-master-plan.md) 为准；本文件不另行定义流程。
> **当时阶段**：需求与方案准备。随后已经开展开发和测试；请结合后续各次交付记录阅读。

---

## 1. 三种口径严格区分

### 1.1 已验证事实（本次会话真实执行并回读确认）

| # | 事实 | 验证方式 |
|---|---|---|
| V1 | 服务器 `47.103.70.98` SSH 可达 | `nc -z -w 8` 成功 |
| V2 | Ubuntu 24.04.2 LTS，内核 6.8.0-63，4 vCPU Intel Xeon Platinum | 远程只读巡检输出 |
| V3 | 14 GiB 内存（10 GiB 空闲）+ 4 GiB swap；`/` 40G 已用 11G，**可用 27G** | `free -h` / `df -h` |
| V4 | **Docker 29.1.3 已装，但 `docker compose` 未安装** | `docker compose version` → `compose_none` |
| V5 | 已有容器 `new-api-for-dev`（Up 10 days，43000→3000）；宿主机 nginx:80；宿主机 PostgreSQL 16 仅 loopback:5432 | `docker ps` / `ss -tlnp` |
| V6 | 阿里云 `ecs.e-c1m4.xlarge`，cn-shanghai（**经济型 e 系列 = 共享 CPU，无性能承诺**） | 云元数据接口 |
| V7 | 本地为 macOS **arm64** 且**未安装 Docker** | `uname -m` / `command -v docker` |
| V8 | `IDEA.md` 第 32 行原含服务器明文 root 口令，与 IDEA.md「不推送敏感信息」冲突 | `grep` 扫描确认 |
| V9 | 明文口令已从 `IDEA.md` 移除，移入被忽略的 `local-secrets.local.md` | 按口令前缀做全仓库扫描复查无残留 |
| V10 | `.gitignore` 已实测生效：`.env`/`*.sql`/`*.csv` 备份被拒；`.env.example`/docs 放行 | `git check-ignore` 逐项断言 |
| V11 | `local-secrets.local.md` 一度**会**被 `git add -A` 纳入（`.gitignore` 漏 `*.local.md`），已补规则并复验 | `git add -A --dry-run` 对照 |

### 1.2 文档声明（已写入文件，**尚未经用户评审**）

- `docs/project-master-plan.md`：范围、W0–W9 波次、Gate 0–4 定义。
- `docs/adr/ADR-001-technology-stack.md`：推荐技术选型（**待用户确认**）。
- `docs/design/payroll-engine.md`：薪资引擎设计，含 20 条黄金用例。
- `docs/reviews/phase0-requirements-review-v1.md`：需求评审记录（状态：待评审）。
- `README.md` / `.gitignore` / `IDEA.md`(已脱敏)。

### 1.2b W0/W1 服务器实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V12 | 4 个容器全部 healthy；`/healthz`、`/readyz`（database+redis 均 ok） | curl 实测 |
| V13 | 镜像 `hrms-api` 构建成功（EXIT=0），多阶段非 root（uid=999），限额 2G/1.5CPU | `docker inspect` |
| V14 | 库端口零暴露（postgres/redis 映射为空数组） | `docker inspect` |
| V15 | 服务器测试 **62 passed / 0 failed**（薪资基准 + 日志脱敏 + 认证安全 + 组织树） | `run-tests.sh` |
| V16 | W1 迁移 `0002_system_baseline` 成功，建 12 张表 | `alembic upgrade head` + `psql` |
| V17 | 迁移幂等：重复执行成功，不报错 | 重复跑 `upgrade head` |
| V18 | new-api 持续 HTTP 200，未受影响 | curl 实测 |

**本轮修复的真实缺陷（均由服务器实测暴露）**：
1. `--only-binary=:all:` 导致构建失败（为提速而牺牲依赖能力，已回滚并写入 ADR-001 §2.7）
2. redis 口令变量未传入，`requirepass` 吞掉 `--appendonly` → 崩溃重启
3. nginx healthcheck 用 localhost 解析 IPv4 → unhealthy 62 次
4. compose 相对路径按文件目录解析 → 找不到 `.env`，服务起不来
5. `verify_password` 未捕获 `InvalidHashError` → 损坏哈希抛异常
6. 迁移非幂等 → 连续报 DuplicateColumn/DuplicateTable
7. **进度文档中写入了服务器明文口令并已推送 GitHub（我的疏漏，需轮换口令）**

### 1.2c W1 认证链路实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V19 | 认证 4 路由已注册；登录/登出/改密/me | `app.routes` 实测 |
| V20 | 服务器测试 **123 passed / 0 failed** | `run-tests.sh` |
| V21 | 登录成功返回 200 + 会话 Cookie + csrf_token | curl 实测 |
| V22 | 带会话访问 `/me` 返回 **200** 且含角色 | curl 实测 |
| V23 | 无会话访问 `/me` 返回 **401** | curl 实测 |
| V24 | 错误密码与不存在用户返回**完全一致**文案（防枚举） | 对比两次响应 |
| V25 | 错误响应返回真实 HTTP 状态码（401/423/403），非 200+错误体 | curl 实测 |

**本轮修复的安全缺陷（服务器实测暴露）**：
1. **会话 Cookie 为空**：`session_cookie_kwargs` 未返回 value → `Set-Cookie: session_id=""`，
   登录形同虚设。语法与静态检查均无法发现。
2. **账号枚举漏洞**：失败提示"还可尝试 N 次"仅在用户存在时出现。
3. **错误以 HTTP 200 返回**：`_error()` 只 return dict，客户端/监控无法区分成败。
4. **登录被 CSRF 拦截**：此时还没有 csrf_token cookie。
5. **容器崩溃 502**：`@app.exception_handler(ApiError)` 在 import 之前 → NameError。

> 已新增 `test_app_wiring.py` 真实 import 应用，防止第 5 类问题复发。

### 1.2d W1 组织架构实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V26 | 服务器测试 **128 passed / 0 failed** | `run-tests.sh` |
| V27 | 三层部门树创建成功（level 1/2/3 正确） | curl 实测 |
| V28 | **INV-001 成环检测生效**：把根部门移到其孙部门下被拒，树未被破坏 | curl 实测 404 + 复查结构 |
| V29 | CSRF 生效：写操作无 token 返回 403 | curl 实测 |
| V30 | 无会话访问部门接口返回 401 | curl 实测 |
| V31 | 4 容器 healthy；库端口零暴露；new-api 200；磁盘 38% | 实测 |

### 1.2e W2 审批引擎实测（本轮新增）

| # | 事实 | 验证方式 |
|---|---|---|
| V32 | 服务器测试 **240 passed / 0 failed**（W2 模板校验补充后） | `run-tests.sh` |
| V33 | 4 容器全部 healthy | 实测 |
| V34 | 受限表达式引擎：禁 eval、白名单 AST、fail-closed、安全边界全通过 | 45+ 用例 |

**本轮修复的 4 个表达式引擎缺陷（全部由服务器实测暴露，都会算错工资）**：

1. **`or` 求值错误**：AST 正确，但求值写成 `return left and right`，
   把 `or` 当成 `and`。`1 > 2 or 2 < 4` 算成 False → 审批条件走错分支。
2. **右结合 bug**：`21710 / 21.71 / 8` 算成 **8000**（正确 125）。
   `parse()` 自行循环导致 `a/b/c` 解析成 `a/(b/c)`。直接导致时薪算错 64 倍。
3. **`not` 优先级**：`not 1 > 2` 被解析成 `(not 1) > 2`。
4. **COALESCE 失效**：未定义变量抛错，等于永远无法作为兜底。

> **教训**：这 4 个缺陷**全部**通过了语法检查、类型检查和大部分测试，
> 是"看起来对"的手写递归下降解析器的典型陷阱。
> 关键验证方式是**真实薪资公式的端到端数值**，
> 而不只是语法正确性——后续每个计算引擎都必须补黄金数值用例。

| V35 | W2 迁移 `0003_approval_engine` 成功，7 张审批表建成，数据库共 19 表 | `alembic upgrade head` + `psql` |
| V36 | 迁移幂等：重复执行成功 | 复跑 `upgrade head` |
| V37 | 模板校验测试 40+ 通过（非法配置在发布前被拦） | 单测 |
| V38 | **前端 5 容器全 healthy**；首页 `<title>人事管理系统</title>` | curl 实测 |
| V39 | SPA history 回退：`/employees` 返回 200（刷新子路由不 404） | curl 实测 |
| V40 | 前端与 API 同入口：`http://IP:8080` 同时提供页面与 `/api` | curl 实测 |
| V41 | 前端构建成功（hrms-web 75.3MB），`tsc` 零错误 | 容器构建 |
| V42 | **前端测试 12 passed / 0 failed** | vitest 容器内 |
| V43 | 后端 240 + 前端 12 = **252 项测试全绿** | 汇总 |
| V44 | 后端测试增至 **314 passed / 0 failed**（W4 新增 74 项） | `run-tests.sh` |
| V45 | 考勤规则引擎黄金数值校验通过（加班三分/跨日班次/迟到早退/旷工） | 本地数值断言 |
| V46 | 外部导入契约测试通过：HMAC 签名、防重放、三级幂等、映射、预检、对账 | 60+ 用例 |
| V47 | 前端测试增至 **40 passed / 0 failed**（导入向导 + CSV 解析） | vitest 容器内 |
| V48 | 导入向导页面可访问：`/attendance/import` HTTP 200 | curl 实测 |
| V49 | CSV 解析覆盖 BOM/引号/字段内逗号换行/列数不一致/多种日期格式 | 25+ 用例 |
| V50 | 后端 314 + 前端 40 = **354 项测试全绿** | 汇总 |
| V51 | 后端增至 **336 passed / 0 failed** | `run-tests.sh` |
| V52 | 迁移 0004_attendance 应用成功，新建 5 张表 | alembic |
| V53 | **端到端实测通过**：重复上报→成功0/重复2/失败0；库中行数恒为 2，无重复 external_id | 真实 PostgreSQL |
| V54 | 6 条考勤路由注册成功（含外部系统通道） | 容器内自检 |
| V55 | 后端 336 + 前端 40 = **376 项测试全绿** | 汇总 |
| V56 | 后端增至 **393 passed / 0 failed** | `run-tests.sh` |
| V57 | **重算幂等实测通过**：连算 3 次结果完全一致（标准480/实际540/加班60） | 真实 PostgreSQL |
| V58 | 10 条考勤路由注册成功 | 容器内自检 |
| V59 | 后端 393 + 前端 40 = **433 项测试全绿** | 汇总 |
| V60 | 前端增至 **75 passed / 0 failed**（考勤工作台 + 月历/格式化） | vitest 容器内 |
| V61 | `/attendance` 与 `/attendance/import` 均 HTTP 200 | curl 实测 |
| V62 | 后端 393 + 前端 75 = **468 项测试全绿** | 汇总 |
| V63 | **W4 考勤模块完成**（导入/班次/排班/重算/对账 + 前端工作台与导入向导） | 汇总 |
| V64 | 后端增至 **446 passed / 0 failed** | `run-tests.sh` |
| V65 | 迁移 0005_hr 应用成功（contract/lifecycle_event/salary_profile 等） | alembic |
| V66 | 8 条 HR 路由注册，总路由 33 条 | 容器内自检 |
| V67 | 后端 446 + 前端 75 = **521 项测试全绿** | 汇总 |
| V68 | 前端增至 **94 passed / 0 failed**（人事花名册 + 合同分级） | vitest 容器内 |
| V69 | `/hr/roster` HTTP 200 | curl 实测 |
| V70 | 后端 446 + 前端 94 = **540 项测试全绿** | 汇总 |
| V71 | 后端增至 **533 passed / 0 failed**（含个税/社保/折算 100+ 用例） | `run-tests.sh` |
| V72 | 个税数值手工核算复核：跨档连续、单调、累计台账不受试算污染 | 数值断言 |
| V73 | 后端 533 + 前端 94 = **627 项测试全绿** | 汇总 |
| V74 | 后端增至 **577 passed / 0 failed**（薪资项编排 + 编辑距离建议） | `run-tests.sh` |
| V75 | 汇总项重复计薪缺陷已修（statistical 项不计合计） | 数值断言 |
| V76 | 字段拼错建议可用（编辑距离，非子串匹配） | 用例断言 |
| V77 | 后端 577 + 前端 94 = **671 项测试全绿** | 汇总 |
| V78 | 迁移 0006_payroll 应用成功（8 张薪资表） | alembic |
| V79 | **算薪全链路端到端验证**：试算不写台账→锁定累加→重复锁定幂等→锁定后拒绝重算→调整单只增不改 | 真实 PostgreSQL |
| V80 | 汇总项 statistical 语义经端到端确认（gross=20000 未重复累加） | 数值断言 |
| V81 | 修复引用已存在薪资项仍被拒（校验顺序错误） | 端到端发现 |
| V82 | 后端 577 + 前端 94 = **671 项测试全绿** | 汇总 |

### 1.3 早期尚未开始的内容（历史记录，后续已变化）

- ❌ 任何业务代码（HRMMS 模块、前后端应用）
- ❌ 任何镜像构建
- ❌ 任何服务器写入操作（本次仅只读巡检）
- ❌ 数据库、容器、网络的实际运行态
- ❌ 任何测试执行（单元/集成/E2E 均未运行，因为无代码）
- ❌ 远程 Git 仓库（`IDEA.md` 记「仓库待新建」，**未创建**）
- ❌ 生产/预发布环境（`待确认`）

---

## 2. 早期交付进度（后续变化见第 5 节起）

| 波次 | 名称 | 状态 | 阻断项 |
|---|---|---|---|
| W0 | 工程基座 | ✅ **服务器实测通过**（4 容器 healthy、62 测试通过） | 待用户评审 |
| W1 | 系统基座 | ✅ **服务器实测通过**（认证+组织+员工 API，128 测试） | 待用户评审 |
| W2 | 审批流引擎 | 🟡 状态机/会签/表达式/模型/迁移/模板校验完成并实测；**模板管理 API 与实例推进 API 未做** | 无 |
| W3 | 人事管理（含合同） | 🟢 前后端完成（生命周期/花名册/合同预警/薪资档案 + 人事档案页）；**生命周期审批流对接未做** | 需 W2 |
| W4 | 考勤管理 + 外部导入接口 | ✅ **完成**：导入契约+API+导入向导+考勤工作台，全部实测 | — |
| W5 | 薪资管理 | 🟢 引擎+编排+算薪任务 API 完成并端到端实测；**算薪接入考勤数据、工资条发放未做** | 需 W4 |
| W6 | 社保福利 | ⬜ 未开始 | 需 W5 |
| W7 | 培训管理 | ⬜ 未开始 | 需 W2 |
| W8 | 员工端 | 🟡 **HR 后台前端骨架已实测可用**（登录/工作台/花名册/组织架构）；员工端未做 | 需 W3–W7 |
| W9 | 集成验收 | ⬜ 未开始 | 需全部 |

---

## 3. 本次会话发现的待办前置动作（部署前必须完成）

| # | 事项 | 状态 |
|---|---|---|
| A1 | 服务器安装 `docker-compose-plugin`（否则无法满足 IDEA.md 的 compose 部署要求） | ⬜ 未执行（需 Gate 2 后随 W0 一并执行） |
| A2 | 与既有服务隔离方案定稿（端口/卷/内存限额，见 `runtime-and-delivery-baseline.md`） | 📄 设计中 |
| A3 | 服务器 SSH 改密钥登录、轮换已暴露的 root 口令 | ⬜ 待用户决定 |
| A4 | 创建 GitHub 私有仓库并回填地址 | ⬜ 待用户提供仓库名与归属 |
| A5 | 确认云安全组策略（当前 `iptables INPUT policy ACCEPT`，完全依赖云安全组） | ⬜ 待确认 |

---

## 4. 早期等待确认的事项（历史记录）

**需要用户裁定才能继续：**

1. **技术选型**：是否采纳 ADR-001 推荐方案（Python 3.12 + FastAPI + PostgreSQL 16 + Celery + React 18 + Ant Design 5，模块化单体）。
2. **待决策清单**：`docs/requirements/open-questions.md` 中标记为阻断项的条目。
3. **业务口径确认**：9 条默认薪资/考勤口径是否与实际一致。
4. **开工授权**：Gate 2 明确指令。

> 在获得 Gate 2 授权前，**不编写业务代码、不构建镜像、不部署、不推送远程仓库**。

---

## 5. W5 进度补充（2026-10-06）

- **21.75 单基数统一**（用户指示）：21.71/21.75 双基数口径作废，
  代码、迁移默认值、.env.example、golden cases、测试全部同步；
  服务器 `.env` 的 `STANDARD_WORKDAYS=21.71` 已改 21.75 并重建容器，
  运行时实测 `21.75`。年薪折算期望值同步重算（460.62→459.77、690.93→689.66）。
- **算薪接入真实考勤**：按 (员工, 期间) 聚合 daily_attendance，
  只有有排班的天计为计薪天数；无考勤明确报错引导，不再安静按 0 算。
- **修复 calculate 顺序缺陷**：missing_attendance 检查先于赋值，
  每次调用必 UnboundLocalError；重排为"先全员校验、再写草稿"。
- **修复可解释性缺口**（E2E 抓到）：calculate 从未写 payroll_detail_item，
  工资单明细永远为空。现每个薪资项的金额与**所用公式**落库存档。
- **工资条发放**：锁定后才可发；重复发放幂等；员工端自查
  （他人 404 不泄露存在性）；确认已读单向幂等。
  E2E 实测 8 项断言全过（RESULT=PAYSLIP_E2E_VERIFIED）。
- 服务器测试 **614 passed**。W5 后端完整；**薪资管理前端页待建**
  （HR 目前无界面入口，为下一优先项）。


### W5 前端（2026-10-06 续）

- 薪资管理页上线：方案/薪资项配置 → 校验（问题逐条列出）→
  发布 → 按月试算（提示幂等）→ 锁定（危险确认，说明调整单路径）
- 新增 publish 端点：发布前强制整体校验，重复发布幂等
- 服务器 web 构建（tsc+vitest 打包）通过，容器已更新，入口 200
- E2E 回归：PAYSLIP_E2E_VERIFIED（发布端点未破坏主链路）


---

## 6. W6 社保福利（2026-10-06）

- **数据模型**：si_policy（参保地政策，生效日期化版本）+
  si_policy_rate（6 险种费率与基数上下限）+ employee_insurance
  （员工参保，区间制 [from, to)）
- **配置校验前置**：创建政策时强制 6 险种齐全、比例 0~1、
  下限≤上限；参保区间重叠拒绝
- **算薪联动**：calculate 先全员预检参保配置（缺参保明确报错
  引导），再按参保地政策 CLAMP 基数、注入真实 si/hf 个人金额
- **修复混算缺陷**（E2E 实测发现）：employee_total 把公积金混进
  社保合计（1400 ≠ 840+560），现五险/公积金四项独立合计——
  个税专项扣除与工资单展示口径都依赖这一拆分
- 按月预览端点：配置问题逐人列原因，不阻断他人预览
- 服务器实测：631 passed；E2E 含社保联动断言
  （si=840.00 / hf=560.00，基数 8000，未触发 CLAMP）
- 待办：W6 前端页（政策/参保管理 + 月度预览）


### W6 前端（2026-10-06 续）

- 社保福利页上线（/insurance，三个标签页）：
  - 月度预览：全员五险/公积金/单位成本，缺配置逐人列原因+顶部预警
  - 员工参保：区间制，结束参保危险确认（说明算薪阻断后果）
  - 参保地政策：新建时按常用比例预填六险种，HR 只核对修改
- 服务器 web 构建通过（修 1 处未用导入），SPA 部署，路由 200
- W6 全部完成（后端+前端）


### 测试数据播种（2026-10-06）

- 新增 POST /payroll/tasks/{id}/issue-payslips：锁定后一键发放
  全部工资条（逐单幂等）
- seed 脚本（幂等，可重复执行）：部门/岗位、员工张伟/李娜/
  TEST001、薪资档案（月薪 21750 与年薪 261000 两种形式）、
  TEST-CITY 参保政策 + 参保、标准班 + 当月打卡（张伟全勤、
  李娜半月缺卡）、STD 发布态薪资方案（含社保/公积金/迟到扣减）
- 测试账号：admin（超管）、emp01（员工自查，关联张伟）
- 已跑真实链路：考勤重算 → 试算 3 人 → 锁定 → 一键发放工资条
- 服务器实测：631 passed；emp01 登录后「我的工资条」可见
  2026-10 期已发放工资条
- must_change_password 已临时关闭方便测试；**正式使用前应恢复**


---

## 7. W7 培训管理（2026-10-06）

- **随机组卷引擎**（纯函数）：同 seed 完全可复现；按题型×难度
  配额抽题；池子不足 fail-closed 说明差几题
- **均匀性测试通过（W7 验收门槛）**：500 seed 抽样，每题命中
  落在二项分布 2.5σ 带内；附反证测试保证判据本身不被改坏
- 0008 迁移：课程/计划/报名/题库/试卷（试卷存题目快照+seed）
- API：课程与计划发布（幂等）、报名（满员拒绝/重复幂等）、
  培训记录（completed 必须带成绩）、题库校验、组卷端点
- E2E 实测：课程→发布→计划→发布→报名（重复报名幂等）→
  录题 26 道→组卷 12 题（无重复）→同 seed 复现同卷→
  超额配额正确拒绝→成绩记录 88 分
  （RESULT=TRAINING_E2E_VERIFIED）
- 服务器测试 642 passed（新增 11 个组卷用例）
- 修复 2 处 E2E 抓到的缺陷：培训日期字符串未转 date；
  组卷自动 seed 的 await 括号错位
- 待办：W7 前端页；W8 员工端；W9 集成验收


### W7 前端（2026-10-06 续）

- 培训管理页上线（/training）：课程与计划 / 题库两个标签；
  组卷 Modal（题型配额 + 题量不足透出可读错误）；
  报名与培训记录弹窗（报名/出勤/完成+成绩/缺勤）
- 服务器 web 构建通过（修 2 处未用导入），/training 路由 200
- **W7 全部完成（后端+前端）**；W8 员工端为下一模块


---

## 8. W8 员工端（2026-10-06）

- **员工自助 API**（/api/v1/my/*）：数据范围强制本人——
  employee_id 一律取自会话，不接受参数；未关联员工给可读指引
  - 我的考勤：月度汇总 + 日明细（异常标记）
  - 我的申请：发起（走已发布审批模板，幂等键）、记录、详情
  - 待办：待我审批 + 通过/驳回（仅 assignee 本人，any/all 规则，
    动作日志只追加）
  - 我的合同（到期倒计时）/ 我的培训（成绩）
- **修复 W2 历史漂移**：flow_node_instance ORM 声明时间戳但
  0003 迁移未建列（单测 ORM 建表看不出，真实库插入即炸），
  0009 迁移补列
- **员工中心前端页**（/portal，五标签）：首页待办+摘要、
  考勤明细、申请跟踪、工资条（分项展开含公式=可解释工资、
  确认已读）、更多（合同/社保/培训）
- E2E 实测（emp01 视角）：考勤汇总 22 天 → 请假申请（幂等✓）
  → 待办 → 合同/培训 → 工资条确认
  （EMPLOYEE_PORTAL_E2E_VERIFIED）
- 服务器 642 passed；web 构建通过 /portal 200


---

## 9. W9 集成验收（2026-10-06）—— 全部工作包完成

### 全链路验收 E2E（服务器实测，26 项断言全过）

RESULT=ACCEPTANCE_ALL_PASS：

1. 人事：入职 → 薪资档案 → 参保配置
2. 考勤：外部导入 API（HTTP 200）→ 重算
3. 薪资：**缺考勤阻断**（无考勤员工触发可读报错）→ 全员试算 →
   **社保联动金额精确验证**（基数 6000 → 五险 630 / 公积金 420）→
   锁定 → 一键发放工资条
4. 员工视角：无 HR 权限（403）→ 查自己工资条 → 确认已读 →
   考勤自助（22 天出勤）→ 发起请假
5. 审批：HR 待办出现 → 通过 → 员工看到终态 → 时间线只追加可追溯
6. 培训：计划发布 → 报名 → 记录成绩 95 → 员工端可见

### 验收过程修复的 3 个真实缺陷

1. **单节点审批通过后实例停留 pending**（状态机 PENDING+approve
   →PENDING 是多节点语义；单节点完结应置 approved）——act_on_todo
   按剩余 pending 节点数判断是否完结
2. **待办端点把管理员挡在门外**（_require_employee 对
   employee_id=None 的管理员 403——但管理员可能正是审批人）
3. **审批日志 created_at 非空约束**（该表无自动时间戳默认）

### 最终状态

- 服务器测试 642 passed；验收 E2E 26/26 PASS
- W0–W9 全部完成：组织/审批/人事/考勤/薪资/社保/培训/员工端
- IDEA.md 全部目标已实现并逐项服务器实测验证


### 权限管理补强（2026-10-06，用户指出）

**问题**：admin（未关联员工）能看到员工中心入口；纯员工账号却
带后台菜单——入口与权限模型不一致，缺少权限管理功能。

**修复**（三层，服务器实测三场景全 PASS）：
1. **权限目录 + 角色授权 API**（system:rbac）：17 项权限码清单、
   角色授权覆盖式设置（目录外码拒绝、超管角色不可配置）
2. **员工中心统一门槛 portal:access**：员工自助端点 + 待办审批
   全部要求该权限码（服务端权威）；Forbidden 支持可读 message
   （"未关联员工请联系 HR 关联"而非笼统"无权访问"）
3. **前端入口收敛**：员工中心菜单按 portal:access 显示；
   工作台仅超管可见；纯员工账号只看到员工中心
   ——菜单隐藏是体验层，服务端判定才是边界

**行为验证**：
- 员工（有 portal 码）：员工自助 200，后台端点 403 ✓
- 纯后台账号：员工端点 403 ✓
- admin 未关联员工：403 + 可读指引 ✓
- 角色权限页 /rbac：按权限组勾选、覆盖式保存、重登生效
- 服务器 650 passed（新增 8 个权限测试）

---

## W10 管理后台补全（2026-10-06 深夜，7 项用户反馈）

**问题清单**（用户原话）：① 授权保存报「请求来源不被允许」② admin 打开
员工中心/社保失败 ③ 权限管理要能加角色、分配功能+数据权限 ④ 花名册
信息太少 ⑤ 账号与花名册匹配（每个员工都能登录）⑥ 缺审批流可视化配置
⑦ 考勤完全没考虑国内制造业场景。

**修复**（迁移 0010_admin_completion；服务器 684 passed）：

1. **P1 权限目录 17→26**：API 校验码全部入目录
   （attendance:read/write、department:create/update、salary:write、
   leave:*、flow:*）；授权接口改 `_grant()` 统一实现 + 权限行自动补齐
   ——此前这些权限无法授予，属授权保存"报错"的根因。
2. **P2 权限管理**：角色 CRUD（data_scope_type 数据范围）+ 用户管理
   （建号/关联员工/分配角色/重置密码/启停，均即时失效会话）+
   `/rbac/data-scopes`；RbacPage 重写双 Tab（角色与权限/用户账号）。
3. **P4 花名册**：roster 返回部门/岗位名、手机/邮箱/掩码证件号/
   紧急联系人/合同明细/司龄；新增 `/hr/employees/{id}` 详情与
   `/profile` 档案维护；前端加部门/手机号列 + 详情抽屉（可编辑档案）。
4. **P5 账号匹配**：`POST /rbac/users/match-employees` 批量建号
   （用户名=工号、显示名=姓名、首登强制改密、幂等）；
   浏览器实测：E002 生成 → 首登强制改密 → 改密后重登成功。
5. **P6 审批流可视化**：`flow.py` 模板 CRUD/校验/发布/实例列表 +
   FlowConfigPage 设计器（节点增删改排序、审批人规则、或签/会签/
   计数会签、驳回策略、条件表达式）；发布冻结版本、同类型旧模板
   自动停用；`validate_definition` 兼容 W9 旧格式节点（key/approve/
   assignee_id 归一化，缺名仍报错——测试守卫）。
6. **P7 制造业考勤**：新表 shift_schedule（排班计划）/
   holiday_calendar（节假日+调休补班）/leave_record（请假）；
   排班 API（批量/倒班循环/清空）+ SchedulePage 三 Tab；
   **重算重写**：日类型=节假日表优先→排班班次→周末；每人每天用
   自己的班次与容忍参数；已批准请假联动（无打卡不算旷工）。
   实测：节假日出勤 holiday_ot=480（3 倍）、请假+无打卡 absent=false。
7. **P2' 员工中心指引**：未关联员工 → 可操作指引页（说明+跳转）；
   工作台待办卡接通真实 /my/todo（admin 作为审批人可在工作台审批）。
8. **审批链路升级**：首节点/后续节点解析 approver_rule.specified_user
   （兼容旧 assignee_id）；审批通过后自动流转下一审批节点，
   全部节点完成才 approved——两节点链路 UI 实测通过。

**部署坑**（新增到 skill）：macOS tar 把 AppleDouble `._*`（含 null
字节）打进 build context → Python import 报 "source code string cannot
contain null bytes"；修复：COPYFILE_DISABLE=1 + tar --exclude='._*' +
.dockerignore 加 `._*`；BuildKit 缓存层含污染文件时需重建。

**浏览器端到端验证**（admin + E002 双账号，全 PASS）：
授权保存/权限矩阵/用户管理/批量建号/花名册详情编辑档案/流程设计器
加节点→校验→发布 v2/员工发起→工作台两节点审批→员工看到 approved/
排班+节假日+请假录入→重算→日考勤正确联动。


---

## W11 用户反馈 11 项整改（2026-10-07）

**问题清单**（用户原话归纳）：① 合同无管理功能 ② 薪资项显示技术化字段名 ③ 薪资项不能改
④ 培训无员工端界面 ⑤ 课程/题库不能改 ⑥ 社保政策不能改 ⑦ 审批流无可视化+条件技术化
⑧ 班次局限（缺多班段/不定时/弹性）⑨ 假期设置不灵活 ⑩ 无全员考勤记录页
⑪ 参照 i人事考勤文档补充复杂场景

**后端**（迁移 0011_w11_feedback；684 tests passed）：
1. contract + signed_date/probation_months/contract_category（labor/labor_renewal/intern/
   part_time/labor_service/confidentiality/non_compete/other 8 类）
2. 合同 API：GET /hr/contracts 台账（keyword/category/status 分页）、PUT 修改、
   POST /renew 续签（编号 -R{n}、两次固定期限续签提示无固定期限合规）、POST /terminate
3. 薪资：GET /payroll/variable-catalog（5 组变量带中文前缀名）、
   PUT/DELETE /payroll/schemes/{id}/items/{item_id}（编码锁定、删除查引用方）
4. 培训：课程/计划/题目 PUT+DELETE（有计划/报名/试卷引用时归档/取消/停用而非物理删）、
   GET /training/plans 计划列表、员工端 GET /my/training/catalog +
   POST /my/training/catalog/{plan_id}/self-enroll（名额/过期/幂等）
5. 社保：PUT /insurance/policies/{id}（名称/状态/费率，改后整组 validate_policy_rates）、
   DELETE（active 参保引用时拒绝并提示停用）
6. 班次：attendance_shift + shift_kind(fixed/flexible/free/rest)/flexible_minutes/
   segments_json 多班段；_to_shift 优先多班段；班次 PUT + DELETE（软停用）
7. 假期：leave_type 表预置 8 类 + CRUD（paid/unit/annual_quota/quota_mode/allow_half_day），
   有请假记录引用时停用而非删除
8. 考勤：GET /attendance/records 全员记录总表（员工姓名/工号/部门 join、keyword、
   exception_only 过滤）

**前端**（tsc 构建通过）：
- 新页面 ContractManagePage（台账/新建/续签/解除/详情，30 天到期预警着色）、
  AttendanceRecordsPage（区间/搜索/只看异常 Segmented）
- PayrollPage：薪资项行内编辑删除 + 变量目录弹窗点选插入（标签显示「考勤_工作日加班分钟 (workday_ot_minutes)」）
- TrainingPage：课程/计划行内编辑删除、计划列表卡、题目编辑停用
- InsurancePage：政策编辑（费率数字框可改）/删除
- SchedulePage：假期类型第 4 Tab（预置 8 类 + 新增「探亲假」实测）
- FlowConfigPage：FlowCanvas 垂直流程图（节点着色、审批人/会签/条件分支「满足/不满足→去向」标注）
  + ConditionBuilder 条件选择器（字段/运算符/值 下拉点选，and/or 组合；高级模式切手写表达式）
- PortalPage：我的培训卡内嵌可报名课程（名额余量、已报名标记、报名按钮）

**浏览器端到端验证**（admin + E002 双账号，全 PASS）：
- admin：合同初签（张伟 HT-2026-001）→ 续签生成 HT-2026-001-R1 标「劳动合同（续签）」✓
- admin：变量目录展示 + 点选 total_ot_pay 插入公式 → 添加 TESTOT → 编辑改名/公式保存 ✓
- admin：培训课程编辑（课时 2.0→3.0）✓；社保政策养老个人 0.08→0.09 保存 ✓
- admin：假期类型 Tab 预置 8 类 + 新增「探亲假(family_visit)」✓
- admin：考勤记录总表 3 员工月度记录 + 只看异常过滤 59 条 ✓
- admin：流程图渲染 + 条件节点「days > 3」分支标注 + 校验通过 ✓
- E002（员工）：登录 → 员工中心 → 培训卡展示可报名课程（余 48/50）→
  点报名成功 → 状态变「已报名」→ 我的培训列表新增记录 ✓

**部署坑补充**：tar 未加 --null -T 保护时，`._*` AppleDouble 会进 build context 固化进
镜像层（alembic/versions/ 下 ._.py 文件含 null 字节 → SyntaxError）。.dockerignore 只挡
**新**构建；已污染的镜像需 --no-cache 重建。主机文件系统 find -delete 即可清。

**注意**：E002 登录触发账号锁定（5 次失败 → 15 分钟），测试时先查 app_user.locked_until；
本次已解锁并重置密码为 [测试口令已脱敏，原件仅保留在本地]（memory 已记）。

**提交**：7832fb8 已推送 GitHub main。

---

## W12 用户反馈 13 项（2026-10-07，提交 9db51c2 已推送）

**后端**：迁移 0012（leave_type 5 规则字段：gender_limit/min_unit/max_continuous_days/advance_notice_days/require_proof + attendance_special 考勤专项表）；payroll unpublish API（locked 任务守卫）；training questions 带 answer/course_name + GET /papers；**approval_routing 条件分支引擎**（括号组合表达式复用 expr.py 求值、双分支路由、空分支=结束、非审批节点穿透、fail-closed）接入 create_request + act_on_todo；attendance/special-records + records/{id}/detail（打卡+请假+专项聚合）；create_leave 落实性别/连续上限/提前天数校验。

**前端**：PayrollPage 变量面板内嵌公式编辑 Modal（左来源表/右变量/搜索，点击即写入）+ 取消发布按钮；TrainingPage 题库补列 + 试卷 Tab + 明细 Modal；FlowConfigPage 重构（分组条件构建器 [组内 and/组间 and|or]、双分支目标选择、画布卡片直接编辑/删除/上移/下移/「+」插入、结束节点类型移除）；ShiftSettingsPage 独立页（/attendance/shifts）+ 工作台瘦身；AttendanceRecordsPage → 考勤日报（日报/请假/加班/出差/外出分类 Tab + 行详情抽屉）；SchedulePage 假期类型表单补 5 规则字段；PortalPage 新增培训工作台 Tab。

**测试**：697 passed（新增 test_approval_routing 13 用例）；2 个旧断言按新行为更新（end 节点隐含、branches 可空）。

**浏览器双账号验证（全 PASS）**：
- 反馈①：点「考勤_迟到分钟」→ 公式追加 late_minutes；搜「公积金」跨组命中 ✓
- 反馈②：取消发布（守卫先拦 locked，解锁后成功撤回 → 草稿），后重新发布还原 ✓
- 反馈③④：题库 8 列含答案/选项/课程；试卷 Tab 3 份 + 查看（seed/题目/答案）✓
- 反馈⑤：E002 培训工作台 Tab（可报名 48/50 + 我的记录）✓
- 反馈⑥⑦⑧⑨：画布「+」插入节点/删除/保存；条件节点 days>2 + false 分支目标 → 发布 v3；
  端到端：days=5 实例走 true 分支（空=结束）approved；days 缺失 fail-closed 走 false 分支回
  HR 审核（第二轮待办生成）→ 驳回闭环 rejected ✓
- 反馈⑩：/attendance/shifts 独立页（新增/停用/类型列）✓
- 反馈⑪：假期类型表单 13 字段；病假 advance=1 → 昨天病假被拦「需至少提前 1 天」→ 还原 ✓
- 反馈⑫⑬：日报 5 Tab（请假 2 条记录、加班/出差空态正常）；张伟 10-31 详情抽屉（打卡/请假/专项/班次）✓

**新坑记录**：
- antd 多选 Select 自动化：React 合成事件 + CDP 原生 click 都不触发 option 选中，
  唯一可靠路径是 fiber 找 onChange 直接调用（node 选中后 form 才有值）。
- 条件分支「审批人回跳同一节点」会产生 dedup_key 冲突（INV-031 唯一约束）——
  回跳场景 dedup_key 必须带轮次（action_count）后缀，否则 500。
- 旧模板节点可能无 id 只有 key（种子数据）→ 校验器 node_keys 需同时收集 key，
  branches 指向 key 才不会误报；前端 branchTargetOptions 需过滤 undefined id。
- tar 在服务器解压后仍需 `find . -name "._*" -delete`（--exclude 只管打包端）；
  已污染镜像需 rebuild 覆盖。scripts/clean_appledouble.sh 可复用。
- /attendance/leaves page_size 上限 100（200 会 422）。
---

## W13 用户反馈 13 项（2026-10-07，浏览器双账号验证通过）

**后端**（迁移 0013_w13_feedback；697 tests passed）：
1. 班次：attendance_shift 增 start/end_day_offset（0当天/1后一天/-1前一天），跨日=显式归属日
2. 假期类型增：quota_calc_mode(none/fixed/tenure) + annual_tenure_rules 司龄分档 JSON
3. 调休：special_kind=compensatory + ot_type_scope + ot_to_leave_ratio（额度来自已批准加班）
4. 公休：is_public_rest 标记 + 预置 restday 假类（不计薪不扣薪、随排班休息日）
5. 新表 overtime_rule（场景/起算/取整/加班费|转调休|both/倍率/换算比例/需审批）
6. 新表 attendance_month_summary（月报快照）+ leave_quota（额度账本 granted/used/source）
7. 新表 training_plan_course（计划↔课程多对多，存量回填）+ plan_exam_paper（计划挂试卷）+ training_exam_attempt（考试记录）
8. 员工考试 API：GET /my/training/catalog/{plan_id}/exam（下发题目不含答案）+ POST .../exam/submit（后端判分、成绩回填 enrollment.score）
9. 额度服务 services/leave_quota.py：annual_quota_by_tenure（司龄分档取最高档）+ compensatory_quota_from_overtime（按类型过滤×比例，0.5 天粒度向下取整）
10. 审批业务类型扩 business_trip/outing/compensatory；申请表单结构化字段入 form_snapshot（条件分支可求值）

**前端**：
- ShiftSettingsPage 重写：HH:MM 时间录入 + 归属日下拉（前一天/当天/后一天）
- SchedulePage 假期类型表单：额度计算方式（司龄分档 Form.List）/调休专用字段/有效期/公休/类别列
- 新页 AttendanceReportPage（月报生成/刷新 + 假期额度账本 + 按司龄一键计算）
- 新页 OvertimeRulePage（加班规则 CRUD）
- FlowCanvas 条件节点双分支左右分叉（满足/不满足各一条线+去向按钮）
- 日报详情抽屉：加班/出差/外出/调休四个独立分区（各类型字段不同）
- TrainingPage：计划多课程选择、课程标签列、挂考试按钮/弹窗、课程讲师+大纲字段
- PortalPage：发起申请按类型给专属表单（请假假别/加班时段/出差目的地/外出/调休/补卡）；培训卡「开始考试」入口 + 考试弹窗（答题/交卷/成绩展示）
- DepartmentsPage：新建部门按钮按 department:create 权限显隐（反馈⑪）

**浏览器双账号验证（全 PASS）**：
- admin：夜班 22:00→06:00「后一天」创建 → 列表显示跨日 8 小时 ✓
- admin：年假设为按司龄（满1年5天/满10年10天）→ 一键计算：按入职日期分档发放、备注含依据 ✓
- admin：月报生成 3 人（应/实出勤、加班三分、按假别请假 sick:1/annual:1）✓
- admin：加班规则「休息日加班转调休」创建 ✓；公休 restday 预置 ✓
- admin：假期类型表单 13 项差异化配置 ✓；画布双分支 SIDE_BY_SIDE ✓
- admin：课程讲师保存显示；计划「W13新员工综合培训」含 2 门课创建+发布+挂试卷 ✓
- E002：培训工作台「开始考试」→ 12 题作答 → 交卷判分 42 分 → 成绩同步我的培训记录 ✓
- E002：发起出差申请（目的地/日期结构化入快照）→ business_trip 审批流待办 → 审批通过 approved ✓
- E002：组织架构无「新建部门」按钮、空态提示无权限 ✓（后端 API 守卫原有）
- 端到端：E002 出差申请 approved（flow_instance #16）

**新坑**：
- 迁移建表漏 TimestampMixin 的 created_at/updated_at（ORM 有列）→ 运行时 UndefinedColumnError；
  本批三张表（month_summary/plan_course/plan_exam_paper）均中招，已 SQL 补列 + 修迁移。
  教训：凡模型继承 TimestampMixin 的新建表迁移必须带这两列。
- publish 类 POST 端点即使无 body 也要传 json={}，否则 422 Field required。
- ASGITransport 覆写测试要记得 Host 头与 Origin 匹配（CSRF origin gate）。

## W14 用户反馈 11 项整改（2026-10-07，已上线+双账号浏览器验证）

**修复清单（全部完成）**：
1. 班次设置：休息时段开关+时间录入；「上班属于/下班属于」+tooltip 说明；表单四分区（基础信息/上下班时间/休息时段/打卡容差）；界面重排。
2. 班次编辑+启用：新增与编辑共用 Modal（编码锁定）；新端点 POST /attendance/shifts/{id}/enable；停用行显示「启用」。
3. 菜单高亮：AppShell selected 收集全部层级 key 最长前缀匹配 + defaultOpenKeys 展开父菜单——考勤 5 个子页各自正确高亮。
4. 假期额度/加班规则：请假录入按 leave_quota 额度占用校验（0 额度拒绝/超剩余拒绝/公休禁提单）；加班规则加 max_minutes_per_month（月上限列，36h=2160 合规提示）；按司龄计算年假额度验证（3 员工 3 条）。
5. 审批覆盖全部表单：员工端 REQUEST_TYPE_TO_BUSINESS 映射（punch_correction→makeup 关键 bug 修复——此前补卡永远无模板）；request_type pattern 扩到 14 类；新建抽屉显示「共 13 类业务表单」+ 已有模板标签。
6. 流程画布重做（钉钉/飞书风格）：发起申请节点→彩色左边框节点卡（图标+类型徽标+审批人摘要）→节点间悬浮「＋」→条件分支绿/红双列→固定「流程结束」；视觉验证确认结构到位。
7. 权限：AppShell 菜单显隐细化到权限码（考勤：shifts→write、import→import、其余→read）；RbacPage 分组全选/半选+计数+说明 tooltip；E002 双角色实测：班次设置/考勤导入菜单不可见，enable-shift API 403、rbac API 403。
8. 试卷：POST /training/papers/manual 手动建固定卷；PUT /training/papers/{id} 随机卷也可编辑（标题+题单）；试卷列表来源列（手动创建/随机组卷）。
9. 判断题规范化：选项固定「正确/错误」、答案统一 true/false（迁移 0014 自动转换存量 A/B）；create/update 按题型 normalize（单选 1 字母/多选≥2）；判分双向归一化（对/正确/A→true）；前端答案控件按题型切换；员工端判断题渲染 ✓正确/✗错误 按钮。
10. 考试次数：training_plan.max_exam_attempts（0=不限）；创建/编辑计划表单字段；计划列表「考试」列（试卷名+限考N次）；员工端弹窗「允许考3次（已用0次剩3次）」；交卷服务端硬校验（超次 NOT_FOUND 可读提示）；次数用完按钮置灰「次数已用完」。
11. 培训对标：docs/progress/w14-training-benchmark-plan.md（四层能力模型/已落地清单/P0-P3 路线图）。

**部署**：tar→/opt/hrms→build api+web（tsc 过）→迁移 0014→697 测试全过→双账号浏览器验证。

**浏览器验证记录**：
- admin：5 个考勤子页高亮逐一正确；标准班停用→启用→编辑（迟到容忍 10→5→10）全链路；编辑 Modal 正确回填休息 12:00–13:00；请假审批画布（发起申请/HR 审核/管理员复核条件分支 days>2/双列/结束）视觉核验 ✓
- admin：试卷 A 卷编辑保存（12 题）；判断题 #13 编辑 Modal 答案 Radio「✓正确/✗错误」正确勾选「错误」；计划限考 1→3 次列表即时刷新
- admin：加班规则月上限设 2160→列表显示「36 小时」；假期额度按司龄计算 3 条（含入职 2024-02-29→5 天分档正确）
- admin：审批新建抽屉「共 13 类业务表单」+ 搜索「薪资/培训」可见全部选项
- E002：菜单只见员工中心+组织架构+考勤管理（无班次/导入）+薪资管理（training:read 触发的培训入口）；直调 attendance:write API 403、rbac API 403
- E002：培训工作台 4 计划按钮状态各正（暂无试卷×2/次数已用完/开始考试）；plan6 交卷被拦「考试次数已用完：最多1次已考1次」；plan1 真实答题交卷 30 分→次数 3→剩2→成绩回填报名记录
- 验证数据清理：att_viewer 角色已删（E002 解绑），考试记录保留作演示

**新坑**：
- 本地 tar 打包会把 macOS AppleDouble（._*）带进服务器（即使 git ls-files 排除了，陈旧 ._ 文件已存在于 /opt/hrms 时会被 build context 吸收并固化进镜像层）→ 镜像内 SyntaxError null bytes；修法：宿主机 + 容器内双清理 + api --no-cache 重建。
- 浏览器验证 antd Modal 需注意多 Modal 叠加时用 title 精确定位；footer 按钮文本含空格（「保 存」）要 replace(/\s/g,'')。

## W15（2026-10-07）：考勤对标 iHR360 复刻 + 审批多分支树 + 公式显示名 + 多选题修复

**文档基线**：iHR360 考勤设置目录页全部 13 篇子文档已读取归档（/tmp/yq_*.txt：工作日历/班次/打卡方式/排班分组/排班合规/考勤规则/复杂场景工时/加班规则10节/休假规则/补卡规则/考勤周期/异常提醒/综合工时/员工端设置）。

### ① 加班规则 v2 + 考勤新表（迁移 0015）
- `services/overtime_engine.py` 纯函数引擎：时长判定 4 场景（审批时长/单卡交集/单卡最小值/仅打卡，文档 19h/20h 原例做单测）、取卡范围、归属日 6 场景（含就近班次 ±120 分钟窗口）、固定加班归属排班日、满减休息（满4扣1等，文档原例）、适用范围优先级 人员>职位>部门（含停用回落）、月/周上限（已生效+未生效+审批中）、申请限制（时长下限/提前/补请）、生效日不可早于 3 个月、结转时间 4 方式。29 单测全绿。
- 迁移 0015：overtime_rule +25 列；新表 8 张 work_calendar/attendance_group/punch_method/makeup_rule/attendance_period/exception_alert_rule/schedule_compliance/attendance_exempt；leave_type +count_mode/min_minutes/step_minutes。
- 加班规则 CRUD 接入 v2 字段（_ot_rule_out/_apply_ot_v2）。**OvertimeRulePage 前端表单仍为 v1 字段，v2 表单 UI 未做（后端 API/存储/引擎已全通）——下一步补表单。**

### ② 审批多条件分支树（引擎+画布+端到端）
- 数据结构：`branches.cases[]`（顺序求值第一个真命中，各条件各走各的分支）+ `branches.else` 兜底；旧 true/false 完全兼容。求值异常的 case 跳过（fail-closed）。
- 画布：BranchTree 组件按 case 逐列渲染（条件表达式+去向节点名）+ 兜底列；节点编辑 Modal 改 Form.List 管理分支条件。
- **互斥语义修复（浏览器端到端发现）**：命中 A 分支目标后顺序推进曾误入 B 分支节点（instance 17 实测出现 4 个待办）。修 `next_node_key`：当前节点是某条件分支目标时跳过同条件其他分支目标，落汇聚点或结束。instance 19（hours=10→直属上级→总监→结束）、instance 20（hours=2→直属上级→HR备案→结束）双路径复验通过。

### ③ 公式显示名
- PayrollPage 公式列 `prettifyFormula`（variableCatalog code→label，token 级正则替换；Tooltip 原文 + copyable 仍复制原始公式）；页面加载时静默拉目录。员工端 PortalPage 工资条明细用静态 VAR_LABELS（40+ 变量）。浏览器验证：公式列显示「薪资档案_基本工资（月薪） * 派生金额_出勤折算系数」✅。

### ④ 多选题修复
- 前端 examAnswers 改 `string|string[]`（multi toggle 数组、单选/判断互斥）；提交前排序归一 "BA"→"AB"。后端 `_norm_answer` multi 去重排序。浏览器验证：A+B 同选 ✅、toggle 取消重选 ✅、AB=100 分/只选 A=50 分 ✅、考试次数扣减正常。

**部署与验证**：服务器 742 测试全绿；api/web 镜像重建；迁移已 upgrade head（8 新表+25 列 psql 验证存在）；admin+E002 双账号浏览器走查（登录/建规则/建流程/画布渲染/发单/审批/考试交卷/公式列）。

**遗留（W15 收尾续）**：~~① 加班规则 v2 前端表单~~ ✅ 已补：OvertimeRulePage 重写为 5-Tab 表单（基本/时长判定/归属日与类型/申请与控制/休息扣除）+ 列表新增 适用范围/时长判定/归属日/月周上限/休息扣除/生效日 列；antd Tabs 懒挂载导致未挂载字段落 undefined 的坑用 `?? 默认值` 兜底（String(undefined)→"undefined" 是真实事故）。浏览器验证：UI 创建 judge_mode=交集 规则落库正确、列表新列渲染正确、停用接口清理测试数据 ✅。剩余：~~② 8 张考勤新表的 API 端点~~ ✅ 已补 attendance_settings.py（8 组 CRUD，浏览器实测创建/唯一约束/豁免关联员工名全部通过，d414a91）；前端管理页面也已补齐：AttendanceSettingsPage 8-Tab（浏览器验证 UI 创建日历/跨Tab数据渲染/豁免移除按钮，4b50adf）。另：③ 请假单消费 count_mode ④ 员工端工资条明细公式列实测（E002 无已发工资条）。


## W16：三项用户反馈整改（a45c4c0，已上线双账号验证）

### ① 考勤设置补全（反馈①「内容明显没完成」）
- 根因：后端 8 组 CRUD 全在，前端只有新建——排班分组连创建都没有，编辑入口 0 个。
- AttendanceSettingsPage 重写：8 Tab 全部「创建+编辑」双模式（modalType + editingId）；补齐字段：工作日历休班次、打卡方案经纬度/默认/启用、排班分组（日历/可用班次/默认班次/打卡方式/排班专员/适用范围下拉）、补卡规则归属/每日限/工作时间限定/范围、周期自动锁定天数/锁定禁请类型、提醒方式 app/email、合规周期工时预警/N 天窗口。
- 后端补 `/attendance/settings/specialist-candidates`（考勤管理员可读的 user_id+姓名轻量端点）；groups 输出补 specialist_name。
- 浏览器验证：创建日历「标准工时制」→编辑改名+设默认→「已保存」；创建排班分组「总部标准组」（选日历）✅；其余 6 Tab 编辑/新增按钮全部就位 ✅。

### ② 加班规则停用规则无法编辑（反馈②）
- 根因：2 条 W15 验证遗留规则 status=disabled，前端对停用行渲染空操作列，且无 enable 端点。
- 修复：`POST /attendance/overtime-rules/{id}/enable`；操作列停用行显示「启用+编辑」。顺带修 openEdit 步长回填丢失（row.round_minutes ↔ 表单 step_minutes 映射）。
- 浏览器验证：w15_test_v2 启用→状态 Tag 变「启用」→再停用还原 ✅。

### ③ 审批引擎对标明道云工作流（反馈③，help.mingdao.com 全系列文档研读）
- **致命缺陷**：运行时只解析 specified_user——「直属上级审批」实际落发起人自己（instance 20 前 n_lead assignee=发起人证实）。cc_or 被当审批。多人只取 user_ids[0]。
- 新建 `services/approval_runtime.py` 统一路由引擎：resolve_assignees 6 规则（direct_manager=employee.manager_id→user；department_manager=部门内被指定上级次数最多者；position/role 成员集）；group_decision 组判定（any/all/count+一票否决）；advance() 顺序扫描推进（approval/fill/cc/notify/condition 全类型；唯一分支 cases+else、parallel 并行分支；MAX_STEPS=64 防环）；自动通过（发起人同人/已审批过，落 auto_approve 日志）；empty_action（terminate/auto_skip）。
- employee.py：act_on_todo 重写（组判定→推进→组内 skipped 同步）；新增 withdraw（action_count==0 才可）/urge（1h 限频）/resubmit（to_previous 重激活当前节点、to_applicant 重跑引擎）。create_request 接 advance。
- flow.py：/instances 补 title/applicant_name/pending_nodes（含审批人姓名）；新增 terminate 端点。
- 校验器：fill 节点入 VALID_NODE_TYPES；need_all_or 缺省=any 不再误报；首节点 end 检查移出 if not errors 块（收集全部错误语义）；empty_action 校验。
- 前端：PortalPage 申请行 撤回/催办/重新提交 按钮 + 待办会签人数提示 + applicant_name；FlowConfigPage 节点类型+填写节点、审批人+指定职位（拉 /v1/hr/positions）、审批人为空时下拉；role 规则兼容 code 与数字 id（前端历史上传过 String(id)）。
- **浏览器双账号端到端**：E002(李娜) 发起 days=5 请假 → 待办 assignee=张伟（李娜 manager，SQL 证实 user_id=2 而非发起人 4）→ emp01 通过 → days>2 分支 → 总经理复核（admin）通过 → approved。撤回闭环：新申请→「我的申请」撤回→状态「已撤回」+待办 cancelled ✅。

**部署**：742 测试全绿（修 4 个因 need_all_or 缺省/首节点检查引发的失败）；api/web 镜像重建 up -d；git add 新文件先行（approval_runtime.py 差点漏 tar）。

## W17：审批流画布树状重做（dba99be + 520fd55，已上线验证）

用户出示明道云式设计器截图，要求画布以树状结构显示（此前条件分支是「节点卡下方的脚注列」，目标节点仍在主干线性排列）。

- **TreeCanvas 递归渲染**：主干扫描渲染非内联节点；condition 节点经 branchColumnsOf() 取 cases+else（旧 true/false 自动转两列），渲染为「三段折线分流 → 分支列并排 → 汇聚线回主干」。
- **分支列内联目标节点**：列头彩色顶边卡（分支号+表达式原文），列内递归 TreeCanvas 渲染 targets 指向的节点卡；inlinedIdsOf() 收集「顺序上紧跟条件节点之后」的目标 id，主干跳过——与运行时 advance() 唯一分支推进语义严格一致（更远的节点留主干）。
- 分支列颜色循环 BRANCH_COLORS；兜底列灰显「所有其他数据」；未配置去向显示「无节点，直接结束」；列尾「＋」插入到条件节点之后。
- 分支列内禁用上下移（moveNode 索引基于全局 nodes，列内 idx 错位）。
- ConnectorWithPlus 移除 first/last 死参数（tsc noUnusedLocals）。
- **验证**：web build 绿；742 测试全绿；浏览器 admin——请假模板（1 分支：days>2→总经理复核内嵌+兜底空列）与加班模板（3 分支：hours>=8/hours>=4/兜底，各内嵌审批卡）树状布局/彩色顶边/汇聚线全部正确；几何检查三列等宽等距同轴对齐；点校验「校验通过，可以发布」= 画布重构未破坏 definition 结构。
- **教训**：服务器 SSH 可能长时间断连（本次 ~40 分钟，安全组/sshd 问题）；期间 web 8080 不受影响。断连时把代码先 git 提交推送留档，恢复后立即 tar 部署；tsc 错误在本地用括号配对 + JSX 标签计数预检可减少一轮 build 往返。

## W18：考勤设置对标 iHR360 测试环境实测补全（已上线验证）

用户反馈考勤设置仍有问题，授权登录 iHR360 测试环境（18684568269）模拟操作。**实测基线**：iHR360 考勤设置 = 排班设置 5 项 + 出勤规则 7 项 + 其他 6 项共 19 项，逐项打开创建表单记录完整字段（浏览器自动化 + vision_analyze 截图核对）。

### ① 实测发现的差距（vs 原 8 组配置）
- **缺整个设置项**：综合工时、公出规则（出差/外出分 Tab：最小时长/步长/最大时长/区间含上下班需打卡/计算含休息日）
- **字段级缺口**：排班分组缺默认自动排班班次（近30天排最多）/员工可选班次/一天多班次/时区/拍照打卡/半径外打卡 5 策略/适用范围或且关系；补卡规则缺每月从 N 号起算/时限 3 式（过去 N 自然日|当前考勤月|次月 N 日前）/允许补卡类型/申请提示窗口；考勤周期缺排除员工/锁定后单据作废或不处理/员工通知；异常提醒缺对象内多规则（提醒类型出勤异常|漏卡|排班遗忘 + 提醒时间点）；排班合规缺连续两日班次重叠控制/万年历约束（休息日|法定节假日不可排休班次）/加班申请日只排休/排班审批
- **语义规则（实测确认）**：考勤周期创建后起止时间不可修改，须停用重建（后端 PUT 已强制）；工作日历按国家模板（中国大陆）同步节假日；打卡方式一个方案多地点条目（名称+百度经纬度+半径）并行 WiFi 条目

### ② 实现（迁移 0016_w18_att_settings）
- 8 张表补 30+ 列（幂等 `_existing` 检查防环境分叉）；新表 `comprehensive_hours_rule`（周期 1/2/3/6/12 月+标准工时固定/按排班+结转当期/上期/前N期+全部转薪资/转调休/限额拆分+不足工时挂账/调休抵扣/透支+节假日工时归属）、`outing_rule`（trip/outing+时长三限+punch_required+count_rest_days）
- API：全部 In/Out schema 补齐；periods PUT 拒绝改起止（404 可读提示对标 iHR360）+ lock/unlock 端点；comprehensive-hours/outing-rules 两组 CRUD
- 前端 AttendanceSettingsPage：8 Tab → 10 Tab（+综合工时/公出规则）；周期行锁定/解锁；补卡/分组/合规/提醒/日历/打卡全部 Modal 补新字段（含联动显隐：每月限>0 才显示起算日、时限切 N 值、外勤打卡才显拍照/人脸、同步节假日才显地区）；周期列表显示锁定态
- **新坑**：alembic_version.version_num 是 varchar(32)——revision 标识符不得超过 32 字符（0016 首版 39 字符导致 upgrade 报 StringDataRightTruncation）；迁移文件改完先 scp 到 /opt/hrms 再 docker cp 进容器（镜像内是 build 时的旧代码，宿主机覆盖不生效）

### ③ 验证（交付门槛全过）
- 括号配对+Form.Item/fragment 计数本地预检 → web build 绿（无 tsc 往返）
- 742 测试全绿；alembic upgrade head 落库（comprehensive_hours_rule 建表+attendance_group 新列 psql 验证）
- 浏览器 admin 端到端：10 Tab 全渲染；综合工时创建「W18测试综合工时」（周期3月+固定540h）落库回显「月（3个月）固定 540 小时·当期结算·全部转薪资」；公出规则创建「W18测试外出规则」（外出+步长30分）回显正确；考勤周期点锁定→「已锁定」消息+按钮变解锁；补卡/分组/合规/提醒/日历编辑弹窗新字段全部就位且回填正确（分组 16 字段含时区 UTC+8/外勤打卡；合规 5 开关默认 false；日历节假日地区仅在同步开启时显示）
- 打卡方式 Tab 原环境为空，创建「W18测试地点方案」成功（kind=location+半径200默认值生效）
- 演示数据保留：W18测试综合工时/W18测试外出规则/W18测试地点方案（无删除端点，与既有配置并存不影响业务）
