# 自研人事系统（SelfDevelop-HRMS）交接文档

> **2026-11-21 出差覆盖工作段只读预览方案与服务器只读核对完成。正式仍 `outing-vp-58edab0-20261121-r2`、迁移0041，API/Web/PostgreSQL/Redis健康；出差申请/记录、公出凭据、核对版本及归属方案/版本/事件0。建议独立选择出差核对版本和出差排班日草稿，连续申报与各日净工作段求交、扣可信请假，重叠出差合并；跨夜班、休息日、旧日期单或外出重叠待核对。仅方案核对PASS / LIMITED-SCOPE，用户已确认新范围，AUTHORIZED / IN PROGRESS；正式运行未变，最终测试及部署待完成；H2-04仍PARTIAL。** [下一单元方案](docs/design/business-trip-coverage-preview-2026-11-21.md)。

> **2026-11-21 明确选择公出核对版本的只读预览已部署。运行 `outing-vp-58edab0-20261121-r2`，迁移沿用0041；独立单版入口，员工日期不得越界，来源变化暂停，不自动选版或启用，旧预览保留，分钟参数仍只展示，不改考勤工资。R1前端专项2失败/6通过记录保留；R2修正明确提示并重新验证完整镜像。R1 API虽层相同但整包标签令编号不同，停止未完成生产测试，未借用结果；R2最终后端两模式各1530项、专项各112项、前端178项/专项8项及5份产物比对通过，247份运行/99份测试一致。Safari隔离两版本180分钟、越界拒绝、双员工独立、来源30→90过期清除及新版本恢复、本人只读完成；正式双账号重新登录只读及100%实际大小完成。原39表原字段/账号一致，正式新版本、公出凭据及所核对事件0，临时资源清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；实际公出计时及出差预览未接入。** [本轮交付](docs/operations/public-outing-version-preview-2026-11-21.md)。

> **2026-11-20 公出规则核对版本已部署。运行 `outing-ver-e7b94b5-20261120-r2`，迁移0041；明确员工和日期、只追加固定参数快照、多草稿对比，不启用、不自动选版、不替换现有预览或改考勤工资。R1回滚后测试对象过期1失败保留，修正测试刷新后R2后端两模式各1508项、专项各90项、前端170项/专项5项及5份产物比对通过，247份运行/97份测试一致。Safari隔离30→90来源变化拒绝与重新读取、旧30不变、同范围两草稿及另一员工出差草稿完成；正式双账号重新登录只读及100%实际大小完成。原39表原字段/账号一致，正式新版本及各类事件0，临时资源清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；计时及版本消费者未接入。** [本轮记录](docs/operations/public-outing-rule-versions-2026-11-20.md)。

> **2026-11-18 出差申报时刻已部署。运行 `trip-times-bd7ea37-20261118-r4`、迁移0040；新单填完整申报日期/时刻，旧单日期及摘要兼容，批准只保存来源、不接计时或工资。最终后端两模式各1483项、专项各65项、前端165项/专项4项及5份产物比对通过，242份运行/95份测试一致。隔离Safari新旧单、次日零点结束日期锁定、恢复批准、取消、本人只读及新单纠正日期/提交撤回完成；正式双账号重新登录只读、100%实际大小完成。旧测试出差16及1节点1动作已备份清理，剩余原资料/账号一致，恢复事务试验通过；新凭据及各版本事件0，临时资源已清理。错误浮条独立截图NOT VERIFIED，原始状态和回滚回查保留，未重复批准补证据。PASS / LIMITED-SCOPE，H2-04仍PARTIAL。下条待确认为历史。** [本轮记录](docs/operations/business-trip-times-2026-11-18.md)。

> **2026-11-18 出差申报时刻下一单元方案与服务器只读核对完成。正式仍 `outing-preview-dd51d94-20261118-r7`、迁移0040，API/Web/数据库/Redis健康。发现旧规范化摘要与来源详情须逐字段兼容，不能给旧单自动加时间或空字段。建议新单必填申报日期时间，旧单保留日期模式；仅补来源，计时和规则版本另接。新业务边界等待用户确认，PLANNED / NOT AUTHORIZED，未改运行/测试代码、业务或部署，未重跑完整测试。H2-04仍PARTIAL。** [下一单元方案](docs/design/business-trip-times-2026-11-18.md)。

> **2026-11-18 公出只读预览已部署。运行 `outing-preview-dd51d94-20261118-r7`，迁移沿用0040；明确员工、日期、外出规则和统一归属草稿，只读求排班净工作段交集、扣可信请假、重叠去重，出差只有日期/跨夜/特殊日历/坏来源待核对，不改考勤或工资。R1/R2夹具、R3/R4提示、R5标题及R6损坏来源缺口记录保留，三反例修复前3失败；最终后端两模式各1469项、专项各30项、前端164项/专项6项及5份产物比对通过，242份运行/94份测试一致。Safari最终隔离180→120自动过期清除、第二员工独立待核对、出差日期及本人只读；正式双账号重新登录只读及100%实际大小完成。原39表原字段/账号一致，归属及原各版本事件0、公出凭据0，临时资源清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；实际公出计时、200人/31天Safari和真实公出未验证。先读 docs/operations/public-outing-preview-2026-11-18.md。** [本轮记录](docs/operations/public-outing-preview-2026-11-18.md)。

> **2026-11-18 公出只读预览方案和服务器只读核对已完成。运行仍 `public-source-f355383-20261117-r3`、迁移0040，入口/数据库/Redis健康，未改运行或测试代码、正式业务或部署，未重跑完整测试。本轮仅现状与设计核对PASS / LIMITED-SCOPE；新预览口径等待用户确认，PLANNED / NOT AUTHORIZED，H2-04仍PARTIAL。不得把方案文档当成已实现功能。** 见[下一单元方案](docs/design/public-outing-preview-2026-11-18.md)。

> **2026-11-17 外出、出差可信审批来源已部署。运行 `public-source-f355383-20261117-r3`，迁移0040；最终批准同事务保存公出和唯一凭据，范围内HR填原因取消，员工本人只读，期间锁定保护，历史不补写。新来源不进入计时，原日报/卡/变更与基线一致。R1夹具14失败和R2首页内部代码显示记录保留，最终R3后端两模式各1439项、专项各21项、4次真实锁等待、前端158项及5份产物比对通过；240份运行/92份测试一致。Safari隔离两单各批准一次、锁定批准/取消拒绝、解锁分别取消、本人及他人隔离，正式双账号重新登录只读及历史不补写提示完成。原39表原字段/账号一致，新凭据和原各版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；公出计时、真实公出和多人批量未验证。** 见[本轮交付与边界](docs/operations/public-outing-source-2026-11-17.md)。

> **2026-11-17 20名员工各自跨月申请与逐单批准Safari补验完成。运行仍 `ot-candidates-330050e-20261117-r1`，迁移0039，未改运行/测试代码或重新部署。20人各自Safari提交10月31日22:00至次日02:00、240等值，20单20凭据，每单操作1；E021资料过期409整笔拒绝而其余19人独立通过，正常重算后最后一单恢复。20人实际及占用各240，均归10月31日，11月1日0；E002下一周期00:00至02:00重复认领拒绝，仍20单、下一周期0。最终656日报1313卡；首/中/末3人本人4小时回读，所有20人提交时本人隔离。准备缺相邻排班、迟到的保存密码提示、原生连接中断和归档目录缺失均保留，先回查后继续，未重复批准补证据。237份运行/89份测试一致，完整测试沿用未重跑。正式双账号重新登录只读、原39表原字段/账号一致，各版本事件0，临时资源清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；同时提交、200人浏览器、一次性批量审批、真实设备和工资结算未验证。** 见[本轮补验与边界](docs/operations/overtime-cap-20-crossnight-2026-11-17.md)。

> **2026-11-17 20人历史月加班上限与三名申请者Safari补验完成。运行仍 `ot-candidates-330050e-20261117-r1`，迁移0039，未改运行/测试代码或重新部署。20人10月完整合成卡及相邻日，640日报；实际60/120/180及其余0。Safari20人版本保存、单人来源待核对阻止启用与恢复、E004新增及最终批准暂停而E002独立通过；停止后E003提交240占用，恢复启用后批准拒绝、撤回释放、180等值通过。最终7单6通过1撤回、6凭据、1282卡及3次启停，实际60/120/180、占用120/180/180，本人1/2/3小时隔离。E004拒绝浮条未完整截取，409及回滚回查保留，未重复批准补证据。237份运行/89份测试一致，完整测试沿用未重跑。正式双账号重新登录只读、原39表原字段/账号一致，各版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；20人逐人申请、一次性批量审批、200人浏览器及真实设备未验证。** 见[本轮补验与范围](docs/operations/overtime-cap-multi-employee-2026-11-17.md)。

> **2026-11-17 考勤设置完整员工候选已部署。运行 `ot-candidates-330050e-20261117-r1`，迁移沿用0039；复现201人时第201名E002遗漏，改为逐页完整读取、总数/重复/缺页核对及失败明确重试，不提供部分名单，每个上限版本最多200人保持不变。修复前回归6失败/1通过保留，最终后端两模式各1418项、专项各46项、前端155项及5份产物比对通过；237份运行/89份测试一致。Safari隔离E002恢复、第二页503清空候选与重试恢复、20人未来自然月预览保存启用（唯一1版本1事件）；API200人返回200份、201人422及E002管理员接口403。正式双账号重新登录只读完成，原39表原字段/账号一致，各版本事件0，临时资源和口令已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；多人实际打卡及批量申请/审批、200人浏览器和工资结算未验证。** 见[本轮修复与验证边界](docs/operations/attendance-employee-candidates-2026-11-17.md)。

> **2026-11-17 已结束自然月加班上限Safari补验完成（准备与首批实操在16日）。运行仍 `ot-limit-c56c847-20261116-r3`，迁移0039，未改运行/测试代码或重新部署。全新隔离admin/E002验证10月31天完整合成上下班卡和自然月版本、360等值提交/390超值拒绝；HR正常导入1卡后整月待重算，新增及最终批准拒绝且旧日报保留；正常重算恢复、仅一次批准，最终3单3凭据。实际300、申请360、去重占用360；本人10月出勤31天/加班5小时/迟到0/缺卡0，11月1日不重复。原生连接和过夜转发中断均先回读恢复，未重复批准。236份运行/88份测试与受测清单一致，完整测试沿用未重跑，17日正式双账号重新登录只读，原39表原字段/账号一致，各版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；真实设备、真实日历、多人批量及工资结算未验证。** 见[本轮补验与边界](docs/operations/overtime-cap-closed-month-2026-11-17.md)。

> **2026-11-16 完整跨月周期加班上限Safari补验完成。运行仍 `ot-limit-c56c847-20261116-r3`，迁移0039，未改运行/测试代码或重新部署。全新隔离admin/E002验证31天周期不完整拒绝、8个周末依据待核对及补齐恢复、420等值提交批准/480超值拒绝、本周期结束日跨夜归600、下一30天独立60及相邻重复认领拒绝；周期排除员工后提交/最终批准暂停、恢复相同关系并重新核对后通过。最终5单5凭据，27份历史日报实际合计300；本周期4天与下一周期均为未来，只验证申请占用。初始规则遗漏和保存前摘要拒绝均保留。236份运行/88份测试与受测清单一致，完整测试沿用未重跑，正式原39表原字段/账号一致，各版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；完整自然月、已结束整期真实打卡及多人批量未验证。** 见[本轮补验与边界](docs/operations/overtime-cap-full-cycle-2026-11-16.md)。

> **2026-11-16 周期加班申请上限跨夜、多员工Safari补验完成。运行仍 `ot-limit-c56c847-20261116-r3`，迁移0039，未改运行/测试代码或重新部署。全新隔离admin/E002/E003实操验证缺日报阻止启用及恢复、跨夜300等值提交/360超值拒绝、同一240上限下E002300批准拒绝回滚而E003240等值批准、驳回释放及恢复300后重提批准、本人资料隔离；最终3份来源凭据，开始日实际240/次日0。相邻排班准备遗漏、原生连接中断和版本名称误选过程均保留，未重复批准或降低标准。236份运行/88份测试与受测清单一致，完整测试沿用同镜像旧结果未重跑。正式原39表原字段/账号一致，各版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；完整自然月、跨月及大批量浏览器未验证。** 见[本轮补验与范围](docs/operations/overtime-cap-enforcement-boundary-2026-11-16.md)。

> **2026-11-16 周期加班申请上限已部署。运行 `ot-limit-c56c847-20261116-r3`，迁移0039；明确员工和完整周期，核对保存后另行启用，检查新增、重提和最终批准；严格缩短可重提但批准仍复核，普通排班不拦，旧设置不自动启用。最终后端两模式各1418项、专项各46项、真实事务等待各1项、前端148项及5份产物比对通过；R2首次前端模拟错误和缺少修改入口的记录保留，R3重新完整验证。Safari隔离双账号缩短、移时拒绝、150超值回滚、120等值批准、启停及新增180拒绝，正式双账号重新登录只读完成。原39表原字段及账号一致，新上限和原各类版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；整月、大批量、跨夜强制限制浏览器实操未验证。** 见[本轮交付与验证边界](docs/operations/overtime-cap-enforcement-2026-11-16.md)。

> **2026-11-14 周期加班预览Safari跨夜、多员工补验完成。运行仍 `ot-cap-9391149-20261113-r1`，迁移0038，未改运行代码或重新部署。全新隔离admin/E002实操验证跨夜原始240/并集300、240超值/300等值、两员工逐人待核对、次日0不重复、相邻认领冲突及撤回恢复、本人4小时与三种申请状态回读。230份运行及86份测试文件、正式原39表原字段/账号一致；完整测试沿用同镜像旧结果，未重跑。临时资源已清理，PASS / LIMITED-SCOPE，H2-04仍PARTIAL；大批量与整月浏览器场景未验证，强制拦截未接入。** 见[本轮补验与范围](docs/operations/overtime-cap-boundary-2026-11-14.md)。

> **2026-11-14 周期加班上限只读预览已部署。运行 `ot-cap-9391149-20261113-r1`，迁移沿用0038；明确员工和完整考勤周期，合并可靠实际原始时段及有效待批/已批申请，重叠只计一次，不用取整封顶结果；跨夜按明确开始日归属，资料不明待核对，不保存版本、不强制拦截。开发完整1403项加独立边界1项、生产完整1404项通过，最终专项两模式各32项、前端143项及5份产物比对通过；前次清单和测试准备失败记录保留，运行镜像未因测试修正改变。Safari隔离E002申请、77/180去重、120超值/180等值、旧结果清除、过期及80分钟恢复、本人回读，正式双账号重新登录只读通过。原39表原字段/账号一致，各类版本事件0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；浏览器跨夜和多员工预览未验证。** 见[交付记录与验证边界](docs/operations/overtime-cap-preview-2026-11-14.md)。

> **2026-11-13 休息日、节假日可信已批准加班的排班限制已部署。运行 `ot-rest-e6b024c-20261112-r1`，迁移沿用0038；明确员工、日期和日历的预览版本另行启用，旧快照不继承开关。仅休息日/节假日生效，待审批不提前限制；排班与最终批准双向保护，取消后释放，跨夜须明确审批加班开始日归属。后端两模式各1372项、专项各9项、前端140项及产物比对通过；首次1项测试对象回滚读取错误已保留并修正。Safari隔离双账号申请、批准拦截与恢复、批准后排班拦截、取消释放及来源回读，正式双账号重新登录只读通过。原39表原字段及账号一致，各类版本事件0，临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，周期加班上限等未接入，浏览器跨夜和循环未验证。** 见[交付记录与验证边界](docs/operations/schedule-overtime-rest-2026-11-13.md)。

> **2026-11-12 日历休息日与节假日排班限制已部署。运行 `calendar-b5b6beb-20261112-r1`，迁移 `0038_schedule_calendar`；按用户确认改为禁止排工作班，明确员工、日期和日历，逐日预览核对后另存版本并启用。节假日/调休优先，依据变化暂停相关操作，跨夜须明确排班日归属；冲突整批保留原排班，旧开关不自动生效。后端两模式各1363项、专项各21项、前端139项及5份产物比对通过；首次专项两处测试错误已保留并修正，同一镜像复测。Safari隔离预览失效/保存启停/工作班拒绝与休息班保存/依据待核对/E002回读，正式双账号重新登录只读完成。原39表原字段及账号配置一致，日历及原各类版本/事件均0，演示与临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；浏览器跨夜、循环及中文原因输入未验证，详见本轮记录。** 见[交付记录与验证边界](docs/operations/schedule-calendar-restriction-2026-11-12.md)。

> **2026-11-12 班次调整即时工时预警已部署。运行 `shift-warn-670c46b-20261112-r1`，迁移沿用0037；保存和启停后核对可见员工已启用的完整周/周期，资料不明待核对，无版本不宣称未超标，只写账号不返回个人工时。后端两模式各1342项、专项各9项；首次前端1项超时，同镜像同断言复核后以每项90秒时限完整重跑134项及5份产物比对通过，非性能验收。Safari隔离63/270超值、56/240等值、停用恢复及E002回读，正式双账号只读完成。原39表原字段及账号一致，相关版本/事件均0，临时资源已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL。** 见[交付记录与验证边界](docs/operations/shift-schedule-warnings-2026-11-12.md)。

> **2026-11-11 考勤周期排班工时预警已部署。运行 `period-e214d8d-20261111-r3`，迁移 `0037_schedule_period_warning`；明确员工和适用完整周期版本另行启用，跨月核对整周期，超值提醒但可保存，周期关系变化或资料不明待核对。最终后端两模式各1333项、专项各23项、前端129项；Safari最终保存启停、240/232小时、损坏名单中文提示及恢复、E002本人刷新和正式双账号只读完成。原39表原字段及账号配置一致，周期/周/期限/重叠/锁定版本及事件0。R1/R2未发布，最终镜像单独完整验证，演示和临时资料已清理。PASS / LIMITED-SCOPE，H2-04仍PARTIAL；员工类型周期、强制上限和通知等未接入。** 见[本轮交付记录](docs/operations/schedule-period-warning-2026-11-11.md)。

> **2026-11-11 每周排班工时预警交付归档完成，实施及Safari验证日期为11月10日。运行 `week-dcfd0fd-20261110-r3`，迁移 `0036_schedule_week_warning`；明确员工和完整周版本另行启用，净工时超值提醒但可保存，等于阈值不提醒，不齐或跨夜归属不明待核对。两模式后端各1310项、专项各18项、最终前端126项通过；Safari隔离48/56小时、跨夜恢复、R3清空整周/补一班及双账号回读、正式双账号只读完成。R3前端文字修正，后端始终同一受测完整镜像。11日复核源码/健康/原39表原字段及账号一致，新周预警/期限/重叠/锁定版本及事件0。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，其他工时上限等未接入。** 见[本轮交付记录](docs/operations/schedule-week-warning-2026-11-11.md)。

> **2026-11-10 两种新增排班期限已完成正式Safari收尾。运行仍 `edit-more-b2db647-20261110-r1`，迁移 `0035_schedule_edit_window`，代码和完整镜像未变；Mac解锁后管理员/E002重新登录只读、新版说明/空版本/本人刷新通过，实际大小、截图2880×1590。原39表原字段/账号配置一致，期限/重叠/锁定版本及事件0。沿用已测两模式各1292项、专项各46项、前端123项，本次未重跑。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，工时上限等未接入。** 见[最终收尾](docs/operations/schedule-edit-more-2026-11-10.md)。以下锁屏待验保留为历史。

> **2026-11-10 提前天数与每月截止日的排班期限已部署。运行 `edit-more-b2db647-20261110-r1`，迁移沿用 `0035_schedule_edit_window`；按用户确认的上海日期、N=0至92及每月1至31含截止当天/短月末处理，新版本保存N且来源修改不改旧版本，本月/上月旧版本兼容。后端两模式各1292项、期限专项各46项、前端123项通过；Safari隔离启停、边界、来源改N保持旧版本及E002本人回读完成，原39表原字段/账号配置一致，期限/重叠/锁定版本及事件0。Mac再次锁屏，部署后正式Safari双账号只读尚未完成：NOT VERIFIED，本轮PARTIAL，H2-04仍PARTIAL；工时上限等未接入。** 见[本轮实施记录](docs/operations/schedule-edit-more-2026-11-10.md)。

> **2026-11-09 排班修改期限已完成收尾。最终运行 `edit-window-copy-93f1413-20261109-r1`，迁移 `0035_schedule_edit_window`；修正旧重叠面板的矛盾提示。Mac解锁后正式Safari管理员/E002重新登录只读通过，隔离期限启停与边界实操证据保留；后端镜像未变，沿用两模式各1262项、专项各16项，新前端122项重新通过。原39表原字段和账号配置一致，期限/重叠/锁定版本及事件0。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，其他期限/工时限制未接入。** 见[最终收尾](docs/operations/schedule-edit-window-2026-11-09.md)。以下锁屏待验保留为初次部署历史。

> **2026-11-09 排班修改期限首批已部署。运行 `edit-window-6c46181-20261109-r1`，迁移 `0035_schedule_edit_window`。按上海保存日期核对，明确员工/排班日期版本另行启用；支持本月及以后、上月及以后，过期新增/覆盖/循环/清空及已引用班次的考勤变更整笔拒绝，名称修改按原锁定等规则检查。后端两模式各1262项、期限专项各16项、前端122项通过，Safari隔离双账号实操完成，原39表原字段和账号配置一致，新期限/重叠/锁定版本及事件0。正式Safari切换管理员时Mac锁屏，双账号重新登录只读尚未完成：NOT VERIFIED，本轮交付PARTIAL，H2-04仍PARTIAL。不可将隔离实操当正式浏览器验收。** 见[本轮记录](docs/operations/schedule-edit-window-2026-11-09.md)。

> **2026-11-09 排班重叠异常范围保护及提示已修正并部署。运行 `overlap-review-250b0b1-20261109-r2`，迁移仍 `0034_schedule_overlap`。损坏名单只暂停相关日期及相邻排班操作，无关日期不误挡；管理页标待核对，正常冲突显示姓名、工号和规则版本，旧表单说明与一分钟重叠拒绝口径一致。最终两模式后端各 1246 项、专项各 13 项、前端 119 项通过，Safari R2隔离与正式双账号只读完成，原39表原字段和账号配置一致；版本/事件、具体锁定/事件仍0。R1仅候选、未部署。PASS / LIMITED-SCOPE，H2-04仍PARTIAL，异常资料不自动修复。** 见[最新验证记录](docs/operations/schedule-overlap-2026-11-09.md)。

> **2026-11-09 相邻排班重叠检查已部署。运行 `overlap-54ede0c-20261109-r1`，迁移 `0034_schedule_overlap`。按用户确认的整体起止含休息、首尾相接允许处理；明确员工日期的新版本另行启用，旧开关不自动启用。手工、循环及已引用班次修改冲突整笔不保存，保留启停历史。两模式后端各 1243 项、专项各 10 项，前端 118 项通过；额外观察真实 PostgreSQL 等待后第二请求拒绝冲突。Safari 隔离实操及重新载入后的正式双账号只读完成，原 39 表原字段和账号配置一致，新版本/事件均 0。PASS / LIMITED-SCOPE，H2-04 仍 PARTIAL。** 见[本轮验证](docs/operations/schedule-overlap-2026-11-09.md)。

> **2026-11-09 员工本人考勤锁定提示已部署。运行 `lock-notice-d8448c9-20261109-r1`，迁移沿用 `0033_attendance_lock`。本人考勤只返回有效锁定日期，包含月界相邻一天，不外露内部原因和其他员工；解锁刷新后移除提示。后端两模式各 1233 项、期间专项两模式各 18 项、前端 116 项通过；Safari 隔离创建/本人查看/原因解锁/月界刷新及正式双账号只读完成，原 39 表原字段和账号配置一致，正式锁定及事件 0。PASS / LIMITED-SCOPE，H2-04 仍 PARTIAL；主动通知、员工确认和自动锁定未接入。** 见[本轮验证记录](docs/operations/employee-attendance-lock-notice-2026-11-09.md)。

> **2026-11-07 期间锁定旧资料保护已修正并部署。运行 `lock-review-5aa49d9-20261107-r1`，迁移沿用 `0033_attendance_lock`。前一日排班缺失、班次无法核对或加班归属异常时明确提示并回滚整笔。后端两模式各 1228 项、专项两模式各 13 项、前端 114 项通过；Safari 隔离修复恢复及正式双账号只读完成，原 39 表原字段和账号配置一致，正式锁定及事件为 0。PASS / LIMITED-SCOPE，H2-04 仍 PARTIAL。** 见[验证记录](docs/operations/attendance-period-lock-2026-11-07.md)。

> **2026-11-07 具体期间锁定已部署。** 运行 `period-lock-bb0874c-20261107-r6`，迁移 `0033_attendance_lock`。明确员工日期的锁定可拦截相关资料写入、审批生效和撤销、日报及月报操作，有原因解锁并保留历史。后端两模式各 1225 项、前端 114 项通过，Safari 隔离及正式双账号只读完成，原 39 表原字段一致。PASS / LIMITED-SCOPE，H2-04 仍 PARTIAL。见[实施与验证记录](docs/operations/attendance-period-lock-2026-11-07.md)。

> **2026-11-07 月报重算提示已修正。** 运行 `month-copy-159d6da-20261107-r1`，迁移沿用 `0032_punch_selection`。隔离 Safari 验证月报过期提示和重算后刷新，正式双账号只读。后端两模式各 1215 项、前端 114 项通过，原 39 表原字段一致。见[验证记录](docs/design/makeup-late-device-conflict.md)。

> **2026-11-07 设备后报与审批补卡选卡已部署。** 运行 `mk-select-35dc1bb-20261106-r2`，迁移 `0032_punch_selection`。普通出勤和审批加班按各自应打时刻选卡。隔离 Safari 复算夜班采用次日 06:00、实际 450 分钟并保留两张下班卡。后端两模式各 1215 项、前端 114 项通过。正式双账号只读，原 39 表原字段一致。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[设计和验证记录](docs/design/makeup-late-device-conflict.md)。

> **2026-11-06 设备原卡更正已部署。** 运行 `mk-correct-b1b8b1b-20261106-r2`，迁移 `0031_punch_correction`。隔离 Safari 验证申请、人工批准和撤销，最终镜像验证原卡恢复及次日卡显示，正式双账号只读。后端两种模式各 1206 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[设计和验证记录](docs/design/makeup-existing-punch-correction.md)。

> **2026-11-06 双侧补卡已部署。** 运行 `mk-both-a1b118c-20261106-r1`，迁移 `0030_makeup_both_punches`。隔离 Safari 验证跨夜申请、批准、整单撤销，正式双账号只读验证默认关闭。后端两种模式各 1205 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[设计和验证记录](docs/design/makeup-both-punches.md)。

> **2026-11-06 补卡异常提示已部署。** 运行 `mk-hint-1cc9527-20261106-r1`，迁移沿用 `0029_makeup_revocation`。Safari 隔离验证当前周期异常，正式双账号只读验证关闭提示。后端两种模式各 1204 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[交付记录](docs/operations/makeup-hints-2026-11-06.md)。

> **2026-11-06 当前考勤周期补卡时限已部署。** 运行 `mk-period-7eb1092-20261106-r1`，迁移沿用 `0029_makeup_revocation`。Safari 隔离验证上期拒绝、本期跨夜补卡批准和入账，正式双账号只读通过。后端两种模式各 1203 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[交付记录](docs/operations/makeup-current-period-2026-11-06.md)。

> **2026-11-06 补卡计次窗口与次月截止已部署。** 运行 `mk-window-031fe91-20261106-r1`，迁移仍为 `0029_makeup_revocation`。后端两种模式各 1200 项、前端 114 项通过，Safari 隔离月度上限和正式双账号只读验证完成。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[交付记录](docs/operations/makeup-rule-windows-2026-11-06.md)。

> **2026-11-06 审批补卡撤销已部署。** 运行 `revoke-66cd96e-20261106-r1`，迁移 `0029_makeup_revocation`。隔离 Safari 验证有原因撤销、重算恢复缺卡和员工回读。正式双账号只读完成。后端两种模式各 1198 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[交付记录](docs/operations/makeup-revocation-2026-11-06.md)。

> **2026-11-06 双日期补卡首批已部署。** 运行 `makeup-6be3a8d-20261106-r2`，迁移 `0028_assignment_basis`。已验证跨夜下班卡、审批入账、目标日报重算及正式双账号只读。后端两种模式各 1198 项、前端 114 项通过。PASS / LIMITED-SCOPE，H2-03 仍为 PARTIAL。见[交付记录](docs/operations/makeup-approval-2026-11-06.md)。

> **2026-11-06 请假额度按实际年度分账已部署。** 运行 `quota-year-98661c5-20261106-r2`，迁移 `0028_assignment_basis`。跨年夜班额度可按实际发生年度分账，批准复核预占方案。后端两种模式各 1193 项、前端 114 项通过，Safari 隔离双账号及正式双账号只读验证完成。本轮 PASS / LIMITED-SCOPE。见[交付记录](docs/operations/leave-quota-year-2026-11-06.md)。

> **2026-11-06 请假考勤按排班日计时已部署。** 运行 `leave-16e7e52-20261106-r2`，迁移 `0028_assignment_basis`。日报引用请假归属方案及实际参与计算的请假时段，资料变化联动月报和工资试算。后端两种模式各 1192 项、前端 114 项通过，Safari 隔离双账号和正式只读验证完成。本轮 PASS / LIMITED-SCOPE，H2-01/H2-02 仍 PARTIAL。见[交付记录](docs/operations/leave-day-ownership-2026-11-06.md)。

> **2026-11-04 排班与打卡归属已部署：运行assign-dc48420-20261104-r1，迁移0028。排班日与明确报送考勤日独立接入普通日报，保存版本和邻日摘要；冲突、暂停及坏引用保留旧结果并保护工资/月报。最终后端两模式各1190项、前端114项，Safari隔离双账号保存启用/预览/450分钟重算/次日详情/暂停拒绝/恢复及正式双账号只读通过。正式原39表原字段一致，新依据为空，正式方案及相关版本/事件/凭据0；演示与转发已清理。Safari菜单均100%，截图2880×1590。本轮PASS / LIMITED-SCOPE，H2-01/H2-02仍PARTIAL，自动配卡等仍仅方案；下一步请假考勤归属与引用保护。** 见[本轮交付](docs/operations/day-assignment-2026-11-04.md)。

> **2026-11-03 跨天归属已部署：运行otx-55a431b-20261103-r2，迁移0027。统一13类具名多方案，人员＞职位＞直属部门＞明确公司默认，同级冲突拒绝、空范围不扩大，版本追加及暂停不回落。实际接入仅开始日审批交集加班，相邻排班与打卡不明则整批暂停。最终后端两模式各1163项、前端113项，Safari最终多方案优先级、跨日240分钟与尾日0、次日详情、暂停保护、取消归零及正式双账号只读通过。正式36表全部字段一致，新归属三表及加班版本/事件/凭据0，演示及转发已清理。本轮PASS / LIMITED-SCOPE；H2-02仍PARTIAL，其余场景只保存方案，下一步逐场景接入打卡配班等消费者。** 见[本轮交付](docs/operations/day-ownership-2026-11-03.md)，R1准备与最终R2证据分开。

> **2026-11-02 当天审批交集计时已部署：运行oti-77805f6-20261102-r4，迁移仍0026；用户确认审批与当天完整上下班打卡求交，工作日剔除排班工作/休息，重叠合并后按日取整。缺一侧卡计0；跨日/坏来源整批暂停，来源指纹和版本引用联动旧结果保护。最终后端两模式各1142项、前端110项，Safari隔离提交/批准/保存启用/77→60重算/详情/取消后60→0及E002本人1→0小时、正式双账号只读完成。正式36表全部字段一致，版本/事件/凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02仍PARTIAL；下一步跨日归属与相邻排班核对。** 见[本轮交付](docs/operations/overtime-approved-interval-2026-11-02.md)。

> **2026-11-02 加班事务专项已核对：新增5项真实独立事务测试，观察数据库锁等待，批准/取消只生效一次，三处写入失败回滚及重试通过；后端两模式各1120项。Safari隔离双账号提交/批准/来源/取消/员工查看及正式双账号只读完成。正式36表全部字段一致、凭据0，演示已清理。仅增加测试和证据，运行仍ots-2e51a6e-20261102-r1、迁移0026，前端110项为历史未重跑。本轮PASS / LIMITED-SCOPE；H2-02仍PARTIAL，下一步审批区间计时口径与版本引用。** 见[本轮核对](docs/operations/overtime-transactions-2026-11-02.md)。

> **2026-11-02 可信加班审批来源已部署：运行ots-2e51a6e-20261102-r1，迁移0026；最终通过同事务生成专项与唯一凭据，时段/小时数一致，历史不补写。范围内经办人明确原因取消，保留审批与来源；变化联动待更新。最终后端两模式各1115项、前端110项，Safari隔离E002提交/admin批准/查看来源/取消/E002只读与正式双账号只读通过。33表原值未变，新关联NULL、正式凭据0，演示已清理。本轮PASS / LIMITED-SCOPE，H2-02整体PARTIAL；审批区间计时和补偿未接入，下一步加班并发/存储故障专项证据，再审批计时。先读docs/operations/overtime-source-2026-11-02.md。** 见[本轮交付](docs/operations/overtime-source-2026-11-02.md)。

> **2026-11-01 首批加班分钟规则已部署：运行ot-fa94c60-20261101-r1，迁移0025；指定员工/当天实际出勤的候选分钟可显式启用版本后应用起算、取整和单日上限，倍率保持现行值。暂停阻止匹配重算、不回落，日报保存依据，输入摘要联动月报/工资过期保护。最终后端两模式各1098项、前端108项；Safari隔离admin启用/77→60重算/详情/暂停拒绝/恢复、E002本人结果及正式双账号只读通过。33表原字段未变，新依据列NULL，正式版本/事件0，演示已清理。本轮PASS / LIMITED-SCOPE；H2-02整体PARTIAL，审批区间/跨日/额外休息/补偿/自定义倍率未接入。下一步可信加班申请与审批生效来源。** 见[本轮交付](docs/operations/overtime-execution-2026-11-01.md)。

> **2026-11-01 加班规则核对版本已部署：运行rules-f91e1ff-20261101-r3，迁移0024；新增只追加快照、明确日期区间、人员/职位/直属部门优先级及冲突拦截，空范围不扩为全公司。仅全公司考勤经办人可管理；未接日报、工资或调休。最终后端两模式各1071项、前端107项，Safari隔离保存/冲突/空范围/选择与双账号、正式双账号只读通过；原33表全部字段未变，新版本表0条，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；下一步H2-02加班首批消费者及版本引用保护。** 见[本轮交付](docs/operations/rule-versions-2026-11-01.md)。

> **2026-11-01 班次校验与统一转换已部署：运行shift-e04d32b-20261031-r1，迁移仍0023；固定/休息/跨夜班共用转换与净工时，未支持定义拒绝保存、启用、排班和重算，旧结果保留。后端两模式各1055项、前端105项；Safari隔离admin/E002实际创建/重算及多班段改名保留、正式双账号只读和33表全部字段比对通过，演示已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；逐段打卡和相邻日期重叠未覆盖，下一步规则范围与生效版本选择。** 见[本轮交付](docs/operations/shift-definition-2026-11-01.md)。

> **2026-10-31 考勤能力说明已部署：运行notice-ae158ae-20261031-r1，迁移仍0023；服务端统一15类说明，设置10类及班次/加班、员工补卡提示明确实际能力，周期操作只称保存锁定标记。后端两模式各1032项（首轮SSH输出中断后生产模式持久日志补验通过）、前端105项，Safari正式admin/E002只读实操与33表全部字段比对通过，临时资源已清理。本轮PASS / LIMITED-SCOPE，H2-01整体PARTIAL；未接入规则仍未接入，下一步统一班次支持范围、校验和转换，再规则版本选择。** 见[本轮交付](docs/operations/attendance-notice-2026-10-31.md)。

> **2026-10-31 H2-01首轮核对**：已完成15类配置/239字段清单、正式只读与Safari双账号核对，核对PASS / LIMITED-SCOPE，H2-01仍PARTIAL；运行版本及业务资料未改，未重跑上一轮完整测试。下一步先补真实能力提示，再统一班次支持范围、校验和转换，之后接规则版本选择。见[核对结果与实施顺序](docs/operations/attendance-capabilities-2026-10-31.md)。

> **2026-10-31 考勤资料与月报更新：已部署 `inputs-7e39b9d-20261031-r1`，迁移0023；排班/班次/节假日性质/打卡变化核对日报摘要，旧日报拦截工资试算，月报保存引用并提示刷新，缺失或过期整批暂停。后端两模式各1028项、前端复核100项；Safari隔离admin/E002导入、重算、月报、试算及正式双账号只读完成，正式业务未改，演示已清理。当前输入/月报/试算衔接PASS / LIMITED-SCOPE；Safari锁定被自动审批拒绝，NOT VERIFIED；H1-04整体PARTIAL。下一步H2-01规则执行能力与适用范围清单，月报精确分摊等仍待补。** 见[本轮交付记录](docs/operations/attendance-inputs-2026-10-31.md)。

> **2026-10-30 考勤与工资衔接更新**：已部署 `basis-c908165-20261030-r2`，迁移0022；请假生效/撤销记录待重算范围，工资草稿保存考勤引用，旧日报或变化后未重算时拒绝试算，引用变化拒绝锁定，已锁金额保留。后端两模式各1020项、前端100项，Safari三账号及正式双账号只读检查完成，演示已清理。本轮PASS / LIMITED-SCOPE；H1-04整体PARTIAL，排班/打卡/班次/节假日及其他规则自动标记、月报保护待补。见[交付记录](docs/operations/attendance-basis-2026-10-30.md)。

> **2026-10-30 历史额度核对更新：已部署 `review-2488f1e-20261030-r1`，迁移0021；HR按年度明确确认历史已用与依据，保留原账及核对历史，旧单变化后重新核对，不自动补扣或退款。本轮PASS / LIMITED-SCOPE，后端两模式各1011项、前端100项，Safari隔离三账号及正式双账号只读检查通过，演示已清理。正式历史金额未代确认，H1-03整体PARTIAL；下一步H1-04考勤过期及工资引用保护。** 见[交付记录](docs/operations/quota-review-2026-10-30.md)。

> **2026-10-30 额度更新：已部署 `quota-c7175a3-20261030-r3`，迁移0020；新请假按排班净工时/自然日计算，申请预占、批准转已用，驳回/撤回/终止释放，跨年整单核对。本轮PASS / LIMITED-SCOPE，后端两模式各997项、前端98项，Safari隔离三账号及正式双账号检查完成，隔离已清理，历史业务未补扣。H1-03整体PARTIAL；缺少历史凭据时拒绝新占用，下一步历史额度核对入口，再H1-04考勤/工资保护。** 见[交付记录](docs/operations/leave-quota-2026-10-30.md)。

> **2026-10-30 请假审批生效更新**：已部署 `completion-a79790d-20261029-r2`，迁移0019；普通请假最终批准与业务记录同事务保存，本轮PASS / LIMITED-SCOPE。后端两模式各979项、前端98项、Safari三账号及数据库回读通过，正式历史资料未改，隔离已清理。有额度或未接入规则时明确拦截，H1-02整体PARTIAL，下一步H1-03/H1-04。见[交付记录](docs/operations/approval-completion-2026-10-30.md)。

> **2026-10-29 员工申请更新**：已部署 `request-89a7563-20261029-r1`，迁移仍0018；六类申请校验、可信身份、独立来源及重复提交保护本轮PASS / LIMITED-SCOPE。后端两模式各952项、前端98项通过，Safari与数据库补验完成、隔离资源已清理。H1-01整体PARTIAL，审批后业务回写H1-02仍OPEN。见[交付记录](docs/operations/request-contract-2026-10-29.md)。

> **2026-10-29 排班与请假分钟数更新**：已部署 `attendance-70e5167-20261029-r1`，迁移仍0018。用户确认所有员工必须先排班，缺少有效排班整批暂停；请假按连续起止区间与净工作段求交集。后端两模式各919项、前端97项通过，隔离Safari已实操并清理，正式历史业务资料未改。D2/额度及工资过期保护仍未完成。见[交付记录](docs/operations/attendance-d1-d3-2026-10-29.md)。

> **2026-10-29 培训与配置人员范围更新**：本轮 **PASS / LIMITED-SCOPE**，运行 `hs01-training-b9b9fe1-20261029-r1`、迁移仍0018；后端两模式各885项、前端97项通过，隔离Safari代报/记成绩/本人记录与配置范围已验证。HS-01整体仍PARTIAL；见[交付记录](docs/operations/hs01-training-scope-2026-10-29.md)。

> **2026-10-29 外部考勤导入更新**：HS-03本轮 **PASS / LIMITED-SCOPE**，已部署 `hs03-a8ab3c3-20261029-r1`、迁移0018；后端两模式各859项、前端97项通过，Safari正式双账号及隔离导入已验证，演示资源已清理。正式设备入口仍关闭，真实设备接入未验证。见[交付记录](docs/operations/hs03-external-import-2026-10-29.md)。

> **2026-10-29 自动测试收尾**：HS-02本轮PASS / LIMITED-SCOPE；接口改密与双浏览器失效、Safari新口令重登已验证，演示资源已清理，不再等待用户。真实浏览器改密表单提交未测，详见[最新结论](docs/operations/hs02-login-security-completion-2026-10-29.md)。

> **2026-10-29 登录安全更新**：已部署 `hs02-ff1a2b4-20261028-r1`，迁移0017，两模式各828项、前端97项。HS-02仍PARTIAL：待用户在独立Safari演示页亲自改密并重登；详见[记录与剩余操作](docs/operations/hs02-login-security-2026-10-28.md)。

> **2026-10-28 后续扩查更新**：社保、考勤、审批管理范围已修复并部署，后端两模式各814项、前端94项，Safari双账号已检查。本轮PASS / LIMITED-SCOPE，HS-01整体仍PARTIAL；见[最新交付与未完成项](docs/operations/hs01-scope-extension-2026-10-28.md)。

> **2026-10-28 本地后续更新**：人事与薪资资料范围已部署，普通员工仅本人；本轮 `PASS / LIMITED-SCOPE`，整体 HS-01 仍 `PARTIAL`。最新版本与未完成项见 [本轮交付](docs/operations/hs01-employee-payroll-scope-2026-10-28.md)。旧文中的版本和遗留以对应日期理解。

> **文档目的**：让任何一位新接手的 AI 编码代理（Codex 等）或工程师，在不翻阅历史聊天记录的情况下，完整、无误地接管本项目。
> **整理日期**：2026-10-27（基于当天对仓库、服务器、会话历史的实际核查，全部数据为实测回读，非凭记忆）
> **权威顺序**：业务范围与流程以 `docs/project-master-plan.md` 为准 → 当前可验证事实以 `docs/progress/project-progress-v1.md` 为准 → 交接操作以本文件为准。三者冲突时，以上游仓库实际代码与服务器实际状态为准。

---

## 1. 项目是什么

自主代码开发的 Web 人事管理系统（区别于此前基于明道云 HAP 的搭建方案），覆盖五大业务模块 + 一个可配置审批流引擎：

- **人事管理**（组织架构、花名册、档案、入转调离、合同全生命周期）
- **考勤管理**（多班次/倒班排班、制造业场景、加班/请假/补卡、外部导入接口）
- **薪资管理**（可配置薪资项/公式、月薪/年薪/计时/计件、个税专项扣除、算薪联动考勤与社保、工资条）
- **社保福利**（参保地政策、员工参保、算薪联动）
- **培训管理**（课程/计划/报名、题库、随机组卷、在线考试）
- **审批流引擎**（多级/条件分支/会签或签/撤回催办/重新提交，全类型可视化设计器）
- **员工端**（员工自助中心 /portal）+ **HR 后台**（权限门控）

原始目标见 `IDEA.md`；**MVP 明确排除**：打卡机硬件协议、银行代发真实对接、税务/社保申报对接、电子签章、手机 App、多租户 SaaS。

**用户核心要求（贯穿全程，不可违背）**：
1. 核心业务规则全部由 HR 在界面配置，不硬编码；
2. 考勤数据外部导入，预留外部 App/设备接口（HMAC 签名 + 防重放 + 三级幂等 + 字段映射 + 对账回执）；
3. 界面必须友好易用，不得交付"能跑但难用"的后台；
4. **部署与测试全部在服务器**（本地禁止装 Docker/数据库/起服务）；
5. 凭据绝不入库。

---

## 2. 当前状态快照（2026-10-27 实测）

| 项 | 状态 |
|---|---|
| **交付进度** | W0–W18 全部完成并上线（W9 起为"上线后按用户反馈逐波整改"模式，W10–W18 每波均为用户实测反馈驱动） |
| **线上入口** | `http://47.103.70.98:8080`（web=200，/healthz=200，当日实测） |
| **容器** | hrms-api-1 / hrms-web-1 / hrms-nginx-1 / hrms-postgres-1 / hrms-redis-1 全部 healthy |
| **数据库迁移** | alembic head = `0016_w18_att_settings`（0001→0016 共 16 个迁移，服务器实测 current 一致） |
| **测试基线** | 服务器 `run-tests.sh` **742 passed**（后端 pytest；前端 vitest 94+ 在 web 容器内） |
| **Git** | `main` 分支 @ `fdb6039`（feat(W18): 考勤设置对标 iHR360），共 157 commits，已推 GitHub |
| **未提交内容** | ⚠️ `docs/testing/`（W18 测试计划/报告/脚本 3 项）**尚未 git add + commit** —— 接手后第一件事就是把它提交，避免丢失 |
| **远程仓库** | `https://github.com/maybe1993/SelfDevelop-HRMS`（私有） |

---

## 3. 仓库结构导览

```
自研人事系统/
├── IDEA.md                    # 项目目标原始输入（用户手写需求）
├── HANDOVER.md                # 本文件
├── apps/
│   ├── api/                   # FastAPI 后端（Python 3.12）
│   │   ├── app/
│   │   │   ├── api/           # 14 个路由模块：auth/org/employee/hr/flow/rbac/
│   │   │   │                  #   payroll/insurance/training/attendance/
│   │   │   │                  #   attendance_schedule/attendance_settings/scheduling/employee
│   │   │   ├── services/      # 24 个纯函数服务（业务规则核心，全部可单测）
│   │   │   │                  #   payroll_calc / payroll_tax / payroll_insurance /
│   │   │   │                  #   attendance_rules / attendance_calc / overtime_engine /
│   │   │   │                  #   leave_quota / exam_generator / expr(表达式引擎) /
│   │   │   │                  #   approval_runtime(审批运行时权威) / approval_routing(旧兼容) /
│   │   │   │                  #   approval_template(校验器) / attendance_import(外部导入契约) ...
│   │   │   ├── models/        # SQLAlchemy ORM（async）
│   │   │   ├── schemas/       # Pydantic In/Out
│   │   │   └── core/          # config/db/security/session
│   │   ├── alembic/versions/  # 0001_baseline → 0016_w18_att_settings
│   │   └── tests/             # 30 个测试文件（含 e2e_acceptance_w9.py 全链路 26 断言）
│   └── web/                   # React 18 + AntD 5 + Vite（tsc strict）
│       └── src/pages/         # 22 个页面（AppShell.tsx 做权限码级菜单显隐）
├── infra/
│   ├── docker-compose.yml     # 5 服务（api/web/nginx/postgres/redis），命令必须 --env-file .env
│   ├── docker/                # api.Dockerfile / web.Dockerfile（多阶段、非 root、资源限额）
│   ├── nginx/                 # hrms.conf / web.conf
│   └── scripts/               # deploy.sh / run-tests.sh（bind mount 挂测试，不打进生产镜像）
├── scripts/                   # clean_appledouble.sh / find_nullbytes.sh / diag_flow14.py（审批路由复现）
├── docs/
│   ├── requirements/          # PRD-v1 / user-stories / open-questions / ai-change-governance
│   ├── adr/                   # ADR-000 阶段基线 / ADR-001 技术选型
│   ├── design/                # 领域模型 / RBAC 安全 / 审批引擎 / 考勤导入契约 / 薪资引擎 / 前端设计 / 运行时基线 / 表达式黄金用例
│   ├── progress/              # ★ project-progress-v1.md（V1-V82 逐条实测记录 + W10-W18 全史）+ w14-training-benchmark-plan.md
│   ├── testing/               # ★ 未提交！W18 测试计划/报告 + scripts/（w18_test_a.py / w18_test_b.py）
│   ├── reviews/               # Gate 0/1 评审记录
│   └── project-master-plan.md # ★ 主计划（波次/门禁/环境实测）
└── local-secrets.local.md     # 凭据文件（.gitignore 排除，绝不入库）
```

后端 api+services 共约 1.56 万行；前端 42 个 TS/TSX 文件。

---

## 4. 技术架构与运行拓扑

- **后端**：Python 3.12 + FastAPI + SQLAlchemy (async, asyncpg) + PostgreSQL 16 + Redis。算薪/考勤/审批等业务规则全部在 `app/services/*.py` 纯函数层，端点薄。
- **前端**：React 18 + Ant Design 5 + Vite + TypeScript strict（`noUnusedLocals` 开启，未用导入会挂服务器构建）。**金额跨线传输一律为 string**（后端 Decimal），前端禁止对金额做浮点运算。
- **表达式求值**：`services/expr.py` 白名单 AST，禁 eval/exec（W2 曾修复 4 个"看起来对"的解析缺陷：or 求值错、右结合、not 优先级、COALESCE 失效——每个计算引擎必须配黄金数值用例）。
- **认证/安全**：argon2 密码哈希、会话 Cookie + CSRF 双门（Origin 门 + double-submit，见 §11）、防账号枚举、登录失败 5 次锁 15 分钟、RBAC 改动即时失效全角色用户会话。
- **部署拓扑**（47.103.70.98，阿里云 ecs.e-c1m4.xlarge 经济型 4C/14G，cn-shanghai）：
  - 唯一对外入口 `:8080`（宿主机 80 被既有 nginx 占用；43000 被既有 `new-api-for-dev` 容器占用——**两者均不得影响**）；
  - postgres/redis **零端口暴露**（仅容器网络内可达）；所有容器设 CPU/内存限额；
  - 代码目录 `/opt/hrms`；服务器 `.env` 为运行时权威配置（gitignored，改配置须同步该文件并重建容器）。
- **本地环境**：macOS arm64、无 Docker。**禁止**本地起任何服务；本地只做编辑、静态检查、纯函数单测。类型门槛 = 服务器 `docker compose build web` 内的 `tsc -b`。

---

## 5. 交付波次全史（W0 → W18）

每个波次的标准：真实跑测试 → 服务器 Docker 验证 → 浏览器双账号走查 → 进度文档留痕 → 提交推送。**"代码写完" ≠ "完成"。**

| 波次 | 日期 | 代表提交 | 内容 | 服务器测试 |
|---|---|---|---|---|
| Gate 0/1 | 10-05 | 60a4251 | PRD/用户故事/8 份设计文档/ADR/评审记录；用户确认技术选型并授权开工（Gate 2） | — |
| W0 工程基座 | 10-05 | 4a29821 | monorepo + Dockerfile + compose + 健康检查 + 测试脚本；修 7 个部署缺陷 | 62 |
| W1 系统基座 | 10-05 | 3e6ff22→bce5519 | 认证/会话/CSRF/组织树(INV-001 成环检测)/员工 API；修 5 个安全缺陷（空 Cookie、账号枚举、假 200、登录被 CSRF 拦、容器 502） | 128 |
| W2 审批引擎 | 10-05 | a48ab15→841cffb | 状态机/会签判定/受限表达式引擎(45+ 用例)/模板校验/迁移 0003；修 4 个表达式求值缺陷 | 240 |
| 前端骨架 | 10-05 | d28f0c4 | React+AntD 管理界面骨架 | 240+12 |
| W3 人事 | 10-05 | f88aa1d→c5b1c39 | 生命周期规则/合同到期预警/花名册+档案页 | 446+94 |
| W4 考勤 | 10-05 | 1e92b12→3516b97 | 考勤规则引擎(黄金用例)/外部导入契约(HMAC+幂等+映射+对账)/导入 API+五步向导前端 | 533+40 |
| W5 薪资 | 10-06 | dcc19c2→b584bba | 个税+社保折算引擎/薪资项编排/算薪任务(试算/锁定/调整)/21.75 单基数统一/工资条发放/薪资前端 | 614→671 |
| W6 社保 | 10-06 | f7f9738→b34dfd3 | 参保地政策(生效版本化)/员工参保(区间制)/算薪联动 CLAMP/五险公积金拆分修混算/前端三 Tab | 631 |
| W7 培训 | 10-06 | c585078→dbb77fc | 随机组卷引擎(500 seed 均匀性验收)/课程计划题库 API/培训前端 | 642 |
| W8 员工端 | 10-06 | 026e5fc→e91b0c6 | /my/* 自助 API(数据范围强制本人)/员工中心五 Tab/flow_node_instance 迁移漂移修复 | 642 |
| W9 集成验收 | 10-06 | f9e74ce + 112591e | 全链路 E2E 26 断言全过(ACCEPTANCE_ALL_PASS)；权限管理补强(权限目录+portal:access+入口收敛) | 650 |
| W10 后台补全 | 10-06 | 0a99919 | 7 项用户反馈：RBAC 双 Tab/花名册详情/批量建号(首登强改密)/流程设计器/制造业考勤(排班+节假日+请假重算) | 684 |
| W11 反馈 11 项 | 10-07 | 7832fb8 | 合同台账/薪资项维护+变量目录/培训员工端/社保编辑/FlowCanvas 可视化/班次多类型/假期 CRUD/考勤总表 | 684 |
| W12 反馈 13 项 | 10-07 | 9db51c2 | 公式编辑 Modal/取消发布/试卷 Tab/员工培训台/条件分支引擎(approval_routing)/班次独立页/考勤日报 5 Tab | 697 |
| W13 反馈 13 项 | 10-07 | 7966219 | 跨日班次(归属日)/假期额度(司龄分档+调休换算)/公休/加班规则 v1/月报/多课程/在线考试/出差外出 | 697 |
| W14 反馈 11 项 | 10-07 | f421b8d | 班次编辑+启用/菜单权限码级显隐/额度校验/14 类申请映射/钉钉风画布/试卷手动建/判断题规范化/考试次数 | 697 |
| W15 考勤对标 | 10-07~08 | 55b117e→5302fb8 | **加班规则 v2 引擎**(4 场景判定/6 场景归属日/满减休息/范围优先级，29 单测)/迁移 0015(8 新表+25 列)/审批多分支树/公式中文名/多选题修复；续：v2 表单、8 组考勤设置 API、8-Tab 设置页 | 742 |
| W16 三项反馈 | 10-08 | a45c4c0 | 考勤设置全 CRUD 补全/加班规则启停/**审批引擎对标明道云**（新建 approval_runtime.py 统一运行时：direct_manager 等 6 种审批人规则、组判定、自动通过、撤回/催办/重新提交） | 742 |
| W17 树状画布 | 10-08 | dba99be+520fd55 | TreeCanvas 递归渲染（分流线+分支列并排+目标节点内联，与运行时推进语义严格一致）；期间 SSH 断连 40 分钟处置 | 742 |
| W18 考勤设置实测 | 10-09 | fdb6039 | 登录 iHR360 测试环境逐项实测 19 个设置项→迁移 0016(30+ 列+综合工时/公出规则 2 新表)/周期锁定语义/前端 8→10 Tab | 742 |
| W18 验证 | 10-09 | （未提交 docs/testing/） | A 线计算联动 27/27 + B 线设置语义 30/30 + 浏览器 4 项，发现 D1/D2/D3 三个缺陷 | — |

---

## 6. 核心业务规则（接手后不得漂移）

1. **21.75 单基数**：月工作日统一 21.75（用户 2026-10-06 指示）。日/时薪折算与加班基数**共用这一个分母**；早期 21.71/21.75 双口径已作废，**永不复活**。改分母必须同步重算所有黄金用例期望值（如年薪 240000×0.5/12/21.75=459.77）。
2. **加班倍率**：工作日/休息日/法定节假日 = 1.5/2/3。倍率、`STANDARD_WORKDAYS` 等均为配置值（服务器 `.env`），公式里禁止硬编码。
3. **薪资方案公式**：变量目录 `GET /payroll/variable-catalog`，显示名约定「来源_中文」（考勤_/薪资档案_/社保公积金_/口径参数_/派生金额_）。**新增公式变量必须入目录**。
4. **算薪状态机**：试算(不写台账)→锁定(幂等，锁定后拒绝重算)→调整单(只增不改)→发放工资条(逐单幂等，他人 404 不泄露存在性)。缺考勤的员工触发可读报错阻断，绝不静默按 0 算。
5. **五险/公积金拆分**：si_* 与 hf_* 独立合计——个税专项扣除与工资条展示都依赖这一拆分，不得混算。
6. **软删约定**：有业务引用的配置（课程/假期类型/班次/政策/薪资项）只能停用/归档/取消并明确告知引用数量，绝不物理删除破坏历史可解释性。
7. **RBAC**：权限目录在 `app/api/rbac.py`（26 码 @W10）。**每个 API 的 has_permission 校验码必须出现在目录里**（漏登记=该功能永远无法授予）；授权接口拒绝目录外码；super_admin 角色不可配置；`portal:access` 是员工端全部自助端点 + 员工中心菜单的统一门槛（服务端判定才是边界，菜单显隐只是体验层）；角色授权变更后**即时失效**该角色全部用户会话。
8. **审批运行时权威 = `services/approval_runtime.py`**（W16 起；`approval_routing.py` 仅剩旧 next_node_key 兼容）。细则见 skill 文件 `references/w16-approval-runtime.md`，要点：
   - 统一入口 `advance(db, inst, nodes, start_key, variables, action_count)`；发起与审批通过后推进共用；
   - 审批人 6 规则：specified_user / direct_manager(employee.manager_id) / department_manager(被指上级次数最多) / position / role(兼容 code 与数字 id！) / expression(按空处理走 empty_action)；
   - 组判定 any/all/count（一票否决优先）；组通过后其余 pending 置 skipped（非 approved，保历史可解释）；
   - 自动通过：发起人同人 / 已审批过（落 auto_approve 日志，不静默）；
   - 分支：`branches.cases[]` 顺序求值第一个真命中（唯一分支）+ `else` 兜底；空 targets = 流程结束（fail-closed）；
   - **回跳同一节点必撞 `uq_flow_node_instance_dedup_key`（INV-031）**：所有创建 FlowNodeInstance 处 dedup_key 必须带 `{action_count}` 轮次后缀，漏一处审批即 500；
   - MAX_STEPS=64 防配置环；校验器"收集全部错误"语义（首节点检查不得放进 `if not errors:` 块）。
   - **画布与运行时一致性约定**：前端 `inlinedIdsOf` 只内联"顺序上紧跟条件节点之后"的分支目标——改推进语义必须同步改内联规则。
9. **员工申请类型扩展四处同步**：request_type pattern + `REQUEST_TYPE_TO_BUSINESS` 映射（punch_correction→makeup）+ flow BUSINESS_TYPES + PortalPage 类型专属表单，漏一处该类型发不出或不可见。
10. **假期额度**（services/leave_quota.py）：tenure 模式按"满 N 年取最高档"；调休额度 = 已批准加班(可按类型过滤) × 比例 ÷ 8h，0.5 天向下取整；请假录入按额度账本校验（无账本不拦截）。
11. **考勤计算入口**：`POST /api/v1/attendance/calculate`（不是 recalc）。链路：排班(`POST /attendance/schedule/assign`)→打卡导入(需 `client_batch_no`)→calculate→查 daily_attendance。日类型优先级：节假日表 > 排班班次 > 周末。
12. **考勤周期语义**（对标 iHR360 实测确认）：创建后起止时间不可修改（PUT 返回 404 可读提示），须停用重建；锁定/解锁端点幂等。

---

## 7. 部署与验证循环（唯一权威路径，全部在服务器执行）

```bash
# ① 本地打包（只打已跟踪文件！新建文件必须先 git add，否则静默漏掉）
COPYFILE_DISABLE=1 git ls-files -z | tar --null -T - --exclude='._*' --exclude='.DS_Store' -czf /tmp/hrms-src.tar.gz
# ② 上传并解压（scp / ssh 均用 ~/.ssh/id_ed25519_apicpm_a1，root@47.103.70.98）
scp -i ~/.ssh/id_ed25519_apicpm_a1 /tmp/hrms-src.tar.gz root@47.103.70.98:/tmp/
ssh -i ~/.ssh/id_ed25519_apicpm_a1 root@47.103.70.98 \
  "tar -xzf /tmp/hrms-src.tar.gz -C /opt/hrms && python3 -c \"import os;[os.remove(os.path.join(r,f)) for r,_,fs in os.walk('/opt/hrms') for f in fs if f.startswith('._') or f=='.DS_Store']\""
# ③ 构建 + 起容器 + 迁移（顺序固定；命令必须带 --env-file .env）
ssh … "cd /opt/hrms && docker compose -f infra/docker-compose.yml --env-file .env build api && \
       docker compose -f infra/docker-compose.yml --env-file .env build web && \
       docker compose -f infra/docker-compose.yml --env-file .env up -d api web && \
       docker compose -f infra/docker-compose.yml --env-file .env exec -T api alembic upgrade head"
# ④ 全量测试
ssh … "cd /opt/hrms && bash infra/scripts/run-tests.sh"
# ⑤ 浏览器双账号走查（硬性交付门槛，见 §9）
```

关键纪律：
- **api 容器无 volume**：镜像内是 build 时代的代码。改代码必须重建镜像；紧急修复用 `docker cp` + `docker commit` 固化，否则重建即回退（W18 实际发生过）。
- 迁移文件改完要先落宿主机 `/opt/hrms` **再 docker cp 进容器**（容器内不读宿主机文件）。
- 一次性 E2E 脚本：scp 到服务器 `/srv/` → `docker cp` 进 `hrms-api-1:/tmp/` → `docker compose … exec -T api sh -c 'cd /app && PYTHONPATH=/app python /tmp/x.py'`。**重建镜像会清空 /tmp，需重新 docker cp**。
- 改配置键：同步改服务器 `/opt/hrms/.env` → 重建容器 → 从容器内 `get_settings()` 回读运行值。
- `tsc` 错误只在服务器 web 构建暴露：红构建 = 类型检查轮，逐条修 `error TS` 后重建（BuildKit 缓存下重跑 ~30s）。
- 多行中文 commit message 用 `git commit -F <file>`（`-m` 会把 `\uXXXX` 字面量写进历史）。

---

## 8. 验收测试基线

| 层 | 内容 | 位置 |
|---|---|---|
| 单测/集成 | 742 passed（`infra/scripts/run-tests.sh`，bind mount 挂 `/opt/hrms/apps/api/tests`，始终测工作树） | 服务器 |
| 全链路 E2E | `tests/e2e_acceptance_w9.py` 26 断言：入职→薪资档案→参保→导入→重算→**缺考勤阻断**→算薪→**社保精确金额**→锁定→发放→员工 403→工资条自查→请假→待办→审批→培训。重构后必须保持全绿 | 服务器 |
| W18 设置验证 | A 线 27/27（真实打卡→calculate→逐字段比对）+ B 线 30/30（设置 API 行为）；脚本在 `docs/testing/scripts/`（w18_test_a/b.py） | 容器内 |
| **浏览器走查（硬门槛）** | **所有验证必须包含前端浏览器登录与真实操作**：admin + 员工（E002）双账号把每个新功能点一遍；HTTP E2E 与单测不能替代。验证 direct_manager 路由需第三账号 emp01（张伟，作 E002 的直属上级） | 服务器 |
| 前端单测 | vitest（web 容器内，94+） | 服务器 |

E2E 写法约定：httpx ASGITransport + 覆写 `get_current_principal`（同步 callable 返回 Principal）；CSRF 双门见 §11；脏库重跑时 create-conflict 查行继续、结尾按唯一键清理。

---

## 9. 未修缺陷与遗留任务（接手后的工作清单）

### 9.1 已确认未修缺陷（W18 验证发现，均不阻塞但已留痕）

| # | 级别 | 现象 | 位置 | 建议 |
|---|---|---|---|---|
| D1 | 低 | calculate 兜底班次取 `shift_rows[0]` **无 ORDER BY**：完全未排班的员工随机落到任一班次（实测曾全员按夜班算） | `apps/api/app/api/scheduling.py:392` | `ORDER BY id` 或仅唯一班次时兜底 |
| D2 | 边界 | 只打一张卡 = missing_punch + absent 并存、工时 0；iHR360 语义为"缺卡≠旷工" | `app/services/attendance_rules.py:165-252` | 需用户评审后再改 |
| D3 | 中 | `load_approved_leave_minutes` 不与班次求交集：全天请假 leave_minutes=1440 而非 480；不影响旷工抑制，但影响按分钟计薪扣减的口径 | `app/api/attendance_schedule.py:654` | 计薪扣减前必须修或确认口径 |

### 9.2 遗留功能项

1. **借调规则**（考勤设置对标 iHR360 的 19 项中未做的低频项之一）；
2. **员工端考勤 App 设置**（同上）；
3. **考勤机对接**（现仅外部导入 API，硬件协议明确排除在 MVP 外）；
4. W15 收尾遗留：请假单消费 leave_type `count_mode` 字段；员工端工资条明细公式列尚未实测（E002 当时无已发工资条）；
5. 培训对标路线图（docs/progress/w14-training-benchmark-plan.md）：及格线/补考重置 → 学习进度/提醒/签到 → 课件/证书 → 数据看板（P0-P3）；
6. `docs/testing/` 三文件未提交（W18 计划/报告/脚本）。

### 9.3 运维/安全遗留

- 服务器 root 口令曾泄漏进 Git 历史（20fa92e 已移除明文）——**建议轮换口令并改密钥登录**（用户一直未处理）；
- `must_change_password` 曾为方便测试临时关闭——**正式启用前必须恢复**；
- 阿里云安全组是唯一网络边界（iptables INPUT 全 ACCEPT）。

---

## 10. 工程红线与高频坑（血泪清单，完整版在 Hermes skill `selfdevelop-hrms-delivery`）

**部署/构建类**
1. macOS AppleDouble `._*`（含 null 字节）三处污染：tar 打包端（`COPYFILE_DISABLE=1` + exclude）、服务器目录（解压后 python 清理）、**已固化进镜像层**（需宿主机+容器内双清理 + `build --no-cache`）。症状：`source code string cannot contain null bytes`。
2. `git ls-files` 只打已跟踪文件 → **新建迁移/页面先 `git add` 再打包**，否则服务器上文件不存在（症状：登录 500 / `Cannot find module './pages/X'` / 新迁移不跑）。
3. **alembic_version.version_num 是 varchar(32)**：revision 标识符不得超过 32 字符（0016 首版 39 字符报 StringDataRightTruncation）。
4. ORM 与迁移漂移对单测**不可见**（测试库走 ORM metadata 建表，真实库只认迁移）。新表继承 TimestampMixin 时迁移 create_table 必须显式含 `created_at`/`updated_at`（server_default now()）；模型加列必配迁移。历史教训：flow_node_instance 缺列、W13 三张新表缺列。

**HTTP/CSRF 类**
5. CSRF 双门（main.py `csrf_origin_guard`）：① 带 Origin 头的请求必须 same-origin（Origin host:port == Host 头）或在 `CORS_ORIGINS`，否则 403 `CSRF_FORBIDDEN`；② 无 Origin 的请求走 double-submit（X-CSRF-Token 头 + csrf_token cookie）。~62 字节的 403 JSON 且 API 无日志 = Origin 门，别去查端点代码。
6. 服务器 curl 自测要 `-H "Host: 47.103.70.98:8080"` 对齐 Origin；httpx 同理。
7. publish 类 POST 端点**无 body 也必须传 `json={}`**，否则 422 Field required。
8. `/attendance/leaves` page_size 上限 100（传 200 报 422）。

**数据/计算类**
9. Pydantic 只用 `pattern=` 校验的 date 字段以字符串到达 → `date.fromisoformat()` 转换后再进 SQLAlchemy，否则 asyncpg `'str' object has no attribute 'toordinal'`。
10. DB Numeric 回读是 Decimal：断言用 `float(row[0]) - expected` 或 `Decimal("840.00")`，`Decimal == float` 恒 False。
11. 容器内脚本连库用 `from app.core.db import get_sessionmaker`；SQL 字面日期直接写，参数化 date=str 会报 operator does not exist（复杂 SQL 走 psql .sql 文件最稳）。psql 账号是 `hrms_app`。

**前端/TS 类**
12. tsc strict + noUnusedLocals：未用导入/未用参数直接挂服务器构建；`Record<string, unknown>` 表单值取数组须 `((v.x as number[] | null) ?? []).map(...)`；大改 TSX 先本地括号配对 + JSX 标签计数预检（省一轮 ~2 分钟构建往返）。
13. AntD：`App.useApp()` message 不接受 `{duration}`；多 Modal 叠加按 `.ant-modal-title` 定位、footer 按钮文本去空格匹配（「保 存」）；modal.confirm 确认按钮文本就是动作词（「通 过」）；自动化选 Select 选项用 mousedown→mouseup→click 序列。

**流程类**
14. 服务器 SSH 断连时：先把改动 `git commit + push` 留档，恢复后立即部署；不要反复盲试（nc 22 不通但 web 200 = 服务器活着，查安全组/sshd）。ssh build 超 600s 会被转后台，用 `docker images --format` 轮询。
15. expect+scp 传文件可能静默 no-op：用 `base64 | ssh 'base64 -d'` + 两端 md5 比对。
16. 测试账号连登失败 5 次锁 15 分钟：先查 `app_user.locked_until`。

---

## 11. 账号、环境与凭据

| 对象 | 值 | 说明 |
|---|---|---|
| 服务器 | `root@47.103.70.98`，SSH key `~/.ssh/id_ed25519_apicpm_a1` | 口令备用值在 `local-secrets.local.md`（gitignored） |
| HR 后台超管 | `admin` | 未关联员工；打开员工中心会得到可读指引而非报错 |
| 员工账号 | `E002`（李娜）、`emp01`（张伟） | emp01 是 E002 的直属上级，用于 direct_manager 审批链验证 |
| 测试员工数据 | 张伟 / 李娜 / TEST001 | TEST001(id=1) 是 W18 验证专用数据载体 |
| 演示配置 | W18测试综合工时 / W18测试外出规则 / W18测试地点方案 | 无删除端点，与既有配置并存 |
| 宿主机共存服务 | 容器 `new-api-for-dev`(:43000)、宿主 nginx(:80)、宿主 PG16(:5432 loopback) | **不得影响** |

⚠️ 测试账号的**口令**按项目红线不入任何入库文件；记录在操作方（Hermes 记忆/用户本人）。接手者需要时向用户索取，或由用户补进 `local-secrets.local.md`。

---

## 12. 会话历史索引（Hermes 会话，供追溯）

| 会话 link | 日期 | 主题 | 对应波次 |
|---|---|---|---|
| @session:default/20261005_100124_462dc2 | 10-05~06 | 按 IDEA.md 完成项目目标并部署服务器（主线大会话，约 5000+ 消息） | Gate0/1 + W0–W9 + 权限补强 |
| @session:default/20261006_221157_5da302 | 10-06~07 | 修复权限、考勤及审批流程问题 | W10 |
| @session:default/20261007_112027_f89508 | 10-07 | 修复人事、薪资、培训、社保、审批与考勤功能问题 | W11 |
| @session:default/20261007_131651_e084e4 | 10-07 | 修复薪资公式、审批流程与考勤培训问题 | W12 |
| @session:default/20261007_150031_cda07e | 10-07 | 修复考勤假期审批与培训管理问题 | W13 |
| @session:default/20261007_183837_8a192c | 10-07 | 修复考勤、审批流、权限与培训管理问题 | W14 |
| @session:default/20261007_201907_e5163f | 10-07~08 | 修复考勤审批薪资及考试功能 | W15 |
| @session:default/20261007_225222_c2ed59 | 10-07~08 | 完善考勤设置与审批流程引擎（含 SSH 断连 40 分钟事件） | W15续/W16/W17 |
| @session:default/20261009_133610_7a703d | 10-09 | 理解并完善考勤设置功能（iHR360 测试环境实测） | W18 |
| @session:default/20261009_145854_fefd57 | 10-09 | 考勤设置测试计划与数据验证 | W18 验证 |

> 注意：会话 `20261009_152749_ebd0ac`（排查郭一澔节假日加班未显示）属于 **iHR360 自定义页面插件项目**（另一个项目），与本仓库无关，勿混淆。

---

## 13. 接手后建议的第一批动作

1. `git add docs/testing/ && git commit`——把 W18 测试计划/报告/脚本入库（唯一未提交内容）。
2. 通读 `docs/progress/project-progress-v1.md`（权威状态记录）+ 本文件 §6/§10。
3. 修 D1（scheduling.py:392 加 ORDER BY，一行）+ D3（leave_minutes 与班次求交集）——均为小改动，改完跑 run-tests.sh 回归 + 浏览器走查。
4. 如需动审批引擎：先读 `references/w16-approval-runtime.md`（Hermes skill 内；如用 Codex 可从本文件 §6.8 获取全部语义），改完先 run-tests.sh 再浏览器三账号验证。
5. 向用户确认：D2 语义是否对齐 iHR360、遗留三项（借调/员工端设置/考勤机）优先级、root 口令轮换。

---

## 14. 一句话工作方式（来自用户的长期反馈）

- 直接、简洁，不要铺垫；先动手查证再回答；
- 每个功能：后端纯函数+单测 → API → 服务器部署+全量测试 → 前端页 → 浏览器双账号走查 → 文档留痕 → 提交推送；
- 诚实报告：未通过绝不说完成；单测绿不等于上线（容器内是旧代码）；浏览器验证是硬门槛。
