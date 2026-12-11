# U6 电脑网页错误提示抽查表

按 `68930b38` 的网页源码选取 50 项，员工端及登录 20 项，HR 后台及对应业务角色 30 项。U6 原标准是抽样 50 条错误提示，100% 说明下一步。查看整块错误提示、同一提示内的按钮及保留的表单内容，核对发生了什么、原因和实际能否按提示继续办理。[易用性标准](../../design/frontend-page-design.md#9-可用性与性能验收标准可测) · [项目文字约定](../../requirements/writing-guidelines.md)

## 如何复核

- **静态**表示在指定源码中找到提示或触发条件。表中的提示是源码预期；标为“样例返回”的文字由服务端返回或由旧网页用例模拟。服务器网页只有实际断言到当前所列文字或动作，才记入该行的已有证据。
- **网页回执**指服务器运行的网页自动化及其对应版本。表中标注旧版或本版。隔离站 Safari 实操按实际日期、版本、角色、提示和操作结果分别登记。本次只读核对资料，`68930b38` 上的电脑 Safari 结果仍待逐项填写。
- 用隔离站演示账号和合成资料。表单项先填齐其余必填项。断开、无权限、响应只读到一半等情况，由服务器网页用例控制单次返回并复验恢复后的点击。可由合成资料自然触发的错误，在 Safari 走实际入口。仅由测试替身触发的分支记服务器实证，避免用不同文字的正常网络错误替代。
- 保存、发放、登记等操作若未收到明确回执，先由业务角色核查原记录和本次结果，再按页面提示重试。记录示例可写“编号｜候选提交｜角色｜复现条件｜实际提示和按钮｜按提示完成的操作｜回执｜结论”。由实际操作人记录，U6 结论待全部 50 项核对后填写。

## 员工端及登录

| 编号 | 从哪里操作、怎样触发 | `68930b38` 源码预期及静态缺口 | 已有实证与待验 |
| --- | --- | --- | --- |
| 01 | 登录页输入测试密码，留空用户名并登录。 | “请输入用户名”。[源码](../../../apps/web/src/pages/LoginPage.tsx#L110-L119) | 静态。待 Safari 补填并重新登录。 |
| 02 | 用已临时锁定的演示账号登录，收到账号锁定回执。 | “账号已被临时锁定以防止暴力破解，请稍后再试，或联系管理员解锁。”有两条行动路径。“暴力破解”对员工偏技术，可说因多次登录失败而暂时锁定，具体原因按实际返回确认。[源码](../../../apps/web/src/pages/LoginPage.tsx#L50-L56) | 静态。用隔离锁定账号核对完整提示和解除后的登录。 |
| 03 | 我的申请至少有两页，翻到第 2 页时只让该次读取失败。 | “申请记录暂时无法读取，原记录没有改变。”同组有“重试”，旧页记录清除。[源码](../../../apps/web/src/pages/PortalPage.tsx#L872-L891) | 旧 `717f14c` 网页断言重试仍读第 2 页，旧 Safari 样本记录第 2 页 503 后原页重试。待本版复验。[网页回执](../portal-request-pages/web-tests.json) · [断言](../../../apps/web/src/test/portal-request-pages.test.tsx#L30-L35) · [旧 Safari](../portal-request-pages/native-isolated.json) |
| 04 | 发起补卡时只让考勤提示读取失败，申请窗口继续打开。 | “暂时无法读取考勤提示，仍可填写补卡申请。”继续填写日期和时刻。[源码](../../../apps/web/src/pages/PortalPage.tsx#L75-L95) | 静态。待服务器网页检查提示、Safari 填写。 |
| 05 | 修改退回的补卡申请，先准备原申请使用两张卡，再将本人的选项收为单张卡。 | “当前规则未开放原补卡方式。请核对并重新选择，或联系考勤管理员。”[源码](../../../apps/web/src/pages/PortalPage.tsx#L1131-L1135) | 静态。待复验改选允许的补卡方式并保留原申请编号。 |
| 06 | 修改退回的培训申请，原计划已取消或已不能报名，另留一项可报名计划。 | “原培训目前不能报名，请重新选择可报名的计划。”[源码](../../../apps/web/src/pages/PortalPage.tsx#L1131-L1135) | 静态。待 Safari 选择可报名计划后复查。 |
| 07 | 新发起请假，在标题输入超过 60 字后提交。 | “标题不超过 60 字”。下一步是缩短标题。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1156-L1164) | 静态。待 Safari 将标题改至 60 字以内。 |
| 08 | 选择需要证明的假别，只选择文件，未点“确认上传”便提交。 | “请先上传这次请假的证明。”同栏说明文件类型、5 MB 上限和“确认上传”。[源码](../../../apps/web/src/components/LeaveProofFields.tsx#L59-L73) | 静态。待 Safari 核对选择、确认上传及提交的顺序。 |
| 09 | 发起调休，留空开始时间，其余项填齐后提交。 | “请填写调休开始时间”。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1188-L1196) | 静态。待 Safari 在开始时间栏改正。 |
| 10 | 发起加班，留空加班时数，其余项填齐后提交。 | “请填写加班时数”。同区提前说明按实际时刻填写和最多两位小数。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1204-L1218) | 静态。待 Safari 核对修正位置与提交。 |
| 11 | 发起出差，留空目的地后提交。 | “请填写目的地”。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1234-L1241) | 静态。待 Safari 填入目的地并核对提示消除。 |
| 12 | 申请补上班卡，填好排班日及实际日期，留空实际打卡时间后提交。 | “请填写实际打卡时间”。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1274-L1295) | 静态。待 Safari 核对时间栏和表单保留。 |
| 13 | 选用已开放的“更正已有上班卡”，更正原因只输入空格后提交。 | “请填写更正原因”。[源码](../../../apps/web/src/pages/PortalPage.tsx#L1282-L1285) · [原因校验](../../../apps/web/src/pages/PortalPage.tsx#L1312-L1314) | 静态。待 Safari 填写原因后继续。 |
| 14 | 我的提醒首次读取失败，随后恢复读取。 | “暂时无法读取提醒，请重试。”卡片提供“刷新”。[源码](../../../apps/web/src/components/EmployeeReminders.tsx#L17-L32) · [操作](../../../apps/web/src/components/EmployeeReminders.tsx#L50-L55) | 静态。待模拟一次读取失败，点“刷新”验恢复。 |
| 15 | 我的提醒对一条未读提醒点“标为已读”，让首次提交失败。 | “暂时未能标为已读，请重试。”保留原条目的按钮。[源码](../../../apps/web/src/components/EmployeeReminders.tsx#L35-L55) | 旧 `f0372d23` 网页断言保留未读且再次点击成功，待本版实操。[回执](../employee-reminders/integrated-web-f0372d23.json) · [断言](../../../apps/web/src/test/employee-reminders.test.tsx#L38-L47) |
| 16 | 发起本人续签申请，选择“续签”后让本人合同清单读取失败。 | “暂时无法读取本人合同。”旁有“重试”，停止选合同。[源码](../../../apps/web/src/components/ContractRequestFields.tsx#L68-L97) | 静态。待验证重新读取后可选合同且清单来自本人。 |
| 17 | 我的合同 → 查看合同原件 → 下载。让首次下载返回带“请稍后重试。”的错误。 | 样例返回“请稍后重试。”，原文件“下载”仍可点击。该句单独看未说明哪个文件，需核对与当前合同及文件行的关联是否清楚。[源码](../../../apps/web/src/components/ContractAttachments.tsx#L28-L45) · [文件区域](../../../apps/web/src/components/ContractAttachments.tsx#L68-L82) | 旧 `5a0e40cb` 网页断言再次点击下载成功，0083 Safari 有正常下载记录；本版失败分支待验。[旧回执](../contract-originals-and-roster/web-5a0e40cb.json) · [断言](../../../apps/web/src/test/contract-attachments.test.tsx#L10-L26) |
| 18 | 培训目录点需要审批的计划的“申请参加”，让第一次提交返回可重试错误。 | 样例返回“暂时未能提交，请重试”。提交窗口保留，可按原申请重试。若触发非标准错误分支，源码的“提交失败”缺少下一步。[源码](../../../apps/web/src/pages/PortalPage.tsx#L481-L510) | 旧 `4c0a2852` 网页断言在原窗口重试且请求编号相同；通用提示未被该用例覆盖。[旧回执](../server-candidate-check/full-run-fba37dfe-20261211.json) · [断言](../../../apps/web/src/test/training-approval.test.tsx#L122-L134) |
| 19 | 我的档案附件下载一份已开放的文件。隔离网页模拟返回的文件大小与清单不同。 | “文件未下载完整，请重试。”使用原文件的“下载”。[源码](../../../apps/web/src/components/PersonnelAttachments.tsx#L36-L53) · [文件按钮](../../../apps/web/src/components/PersonnelAttachments.tsx#L107-L111) | 静态。待服务器模拟不完整文件，核对禁止下载残缺件并允许重试。 |
| 20 | 我的社保选择一月。隔离网页返回另一月资料或遗漏五险、公积金中的一项。 | “暂时无法核对所选月份的参保资料。”按钮“重新读取”。[源码](../../../apps/web/src/components/MyInsurancePanel.tsx#L12-L24) | 静态。待服务器模拟读错月份，再核对原月恢复。 |

## HR 后台及业务角色

| 编号 | 从哪里操作、怎样触发 | `68930b38` 源码预期及静态缺口 | 已有实证与待验 |
| --- | --- | --- | --- |
| 21 | HR 已打开员工列表，读取员工列表被拒。隔离网页对该次读取返回权限不足。 | 浮层“无权查看员工列表”，**缺少可执行下一步**。页面另渲染共用错误区，实际返回可能带进一步说明。验收时保存浮层和错误区，检查是否告诉 HR 应联系谁核对查看权限及员工范围。[浮层](../../../apps/web/src/pages/EmployeesPage.tsx#L59-L74) · [错误区](../../../apps/web/src/pages/EmployeesPage.tsx#L187-L191) | 静态。旧共用组件测试只证明组件样例。待服务器模拟和 Safari 实际权限办理分别核对。[旧组件回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/components.test.tsx#L44-L50) |
| 22 | HR 按当前筛选导出花名册，服务器网页让下载函数以非 `Error` 值拒绝。 | 保底“花名册暂时未能导出，请重试。”正常错误会优先显示返回说明。[源码](../../../apps/web/src/pages/HrRosterPage.tsx#L340-L357) | 静态。待服务器校验保底提示及再次导出使用原筛选。 |
| 23 | HR 提交已填齐的入职档案，服务器网页让保存函数以非 `Error` 值拒绝。 | 保底“入职失败”，**缺少核对档案或重新办理的下一步**，也没有解释失败原因。[源码](../../../apps/web/src/pages/HrRosterPage.tsx#L429-L440) | 静态。待服务器模拟并核对表单与保存状态。 |
| 24 | HR 办离职，填写最后工作日期，留空最后计薪日期并保存。 | “请选择最后计薪日期”。[源码](../../../apps/web/src/pages/HrRosterPage.tsx#L699-L710) | 静态。待 Safari 核对两栏可区分且补填后可继续。 |
| 25 | HR 新建合同，填齐表单后让创建函数以非 `Error` 值拒绝。 | 保底“创建失败”，**未说在什么地方核对合同是否已保存或怎样重试**。[源码](../../../apps/web/src/pages/ContractManagePage.tsx#L132-L154) | 静态。待服务器模拟。 |
| 26 | HR 在有上传权的合同详情选择超过 16 MB 的 PDF。 | “请选择 PDF、JPG 或 PNG 文件，当前每份最大 16 MB。”[源码](../../../apps/web/src/components/ContractAttachments.tsx#L48-L54) | 静态。旧合同专项有大文件拒绝的后台证明，当前网页提示待 Safari 实操。[旧范围](../contract-originals-and-roster/README.md) |
| 27 | HR 给有权管理的员工上传普通档案附件，选择超过 16 MB 的 PDF。 | “请选择 PDF、JPG 或 PNG 文件，每份最大 16 MB。”同时清空选择。[源码](../../../apps/web/src/components/PersonnelAttachments.tsx#L86-L99) | 静态。待 Safari 核对换小文件可继续。 |
| 28 | 社保管理员打开登记参保表单，员工名单首次加载失败。 | “人员名单未读完整，请关闭表单后重试。”下一步明确，“人员名单”可统一称“员工名单”。[源码](../../../apps/web/src/pages/InsurancePage.tsx#L96-L100) | 静态。待模拟首次失败，重开读取且核对无旧名单残留。 |
| 29 | 社保管理员保存已填齐的参保政策，让保存函数以非 `Error` 值拒绝。 | 保底“保存失败”，**缺少说明要核对哪份政策、从哪里重试**。[源码](../../../apps/web/src/pages/InsurancePage.tsx#L168-L190) | 静态。待服务器模拟。 |
| 30 | 考勤管理员在现有补卡详情点撤销，留空撤销原因并确认。 | “请填写撤销原因”，留在确认框，实际撤销尚未请求。[源码](../../../apps/web/src/pages/AttendanceRecordsPage.tsx#L202-L218) | 静态。待 Safari 填写原因后核对回执。 |
| 31 | 考勤管理员用有权导入的合成 CSV，将某行日期填成 `2026/13/03`，在导入前检查查看错误行。 | 样例原说明“日期「2026/13/03」格式无法解析”，页面加“日期格式错误”及“请填写日期，例如 2026-10-05、2026/10/05 或 20261005”。“无法解析”偏技术，行动说明具体。[源码](../../../apps/web/src/api/attendance.ts#L86-L90) | 旧 `dff9ade5` 网页断言提示、逐行原因且确认导入未调用。待 Safari 实文件操作。[回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/shift-import-permission.test.tsx#L64-L87) |
| 32 | 同一入口另用一份 CSV，把一行打卡时间填成 `28:30`。 | 样例原说明“时间「28:30」格式无法解析”，页面加“打卡时间格式错误”和“请按小时和分钟填写打卡时间，例如 08:30 或 08:30:00”。[源码](../../../apps/web/src/api/attendance.ts#L86-L90) | 旧 `dff9ade5` 网页断言打卡时间的专属提示。待用文件改成有效时间并重新检查。[回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/shift-import-permission.test.tsx#L83-L87) |
| 33 | 打卡导入选用含两个同名列的合成 CSV，另有一行有效数据。 | “文件里有空白或同名的列。请给每一列填写不同的名称，再重新选择文件。”[源码](../../../apps/web/src/pages/AttendanceImportPage.tsx#L119-L132) | 静态。与两个不同列名都可能是工号的映射检查是不同场景。待 Safari 改表头并重选。 |
| 34 | 薪资专员在计件导入选择 XLSX 文件。 | “未能读取计件文件”；正文“请选择不超过5MB的CSV文件，可在Excel中另存为UTF-8 CSV。”有可执行操作，“UTF-8 CSV”需确保员工可从 Excel 保存类型辨认。[源码](../../../apps/web/src/pages/PieceworkPage.tsx#L194-L203) · [提示区](../../../apps/web/src/pages/PieceworkPage.tsx#L316-L322) | 旧 `dff9ade5` 网页断言错误格式阻止保存。待 Safari 选择正确格式后复验。[回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/piecework-page.test.tsx#L56-L63) |
| 35 | 薪资专员已打开某员工的计件表单，期间另一有权账号先保存，原账号再提交。 | 标题“提交计件资料时遇到问题”，样例返回“原计件资料已变化，请重新打开核对。”应核对填写内容是否保留，重新打开的是计件原表单。[源码](../../../apps/web/src/pages/PieceworkPage.tsx#L174-L186) | 旧 `dff9ade5` 网页用例模拟 409，并断言原表单内容和文字。真实双登录后的本版提示待验。[回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/piecework-page.test.tsx#L109-L124) |
| 36 | 计件录入选择一个没有有效单价的项目、月份和实际工作部门，点“核对本期单价”。 | 样例“第1条明细：本月没有适用的计件单价，请先设置单价后再提交。”具体项目名和单位随实际返回。[价格规则](../../../apps/api/app/services/piecework_prices.py#L81) · [页面选择和核对](../../../apps/web/src/pages/PieceworkPage.tsx#L280-L303) | 旧 `dff9ade5` 网页断言缺价阻止提交。待普通薪资专员实际分别核对有、无单价维护权时能否按提示处理。[回执](payroll-and-import-web-20261211.json) · [断言](../../../apps/web/src/test/piecework-page.test.tsx#L126-L146) |
| 37 | 手工录入计件，把数量写为负数，或写超过四位小数。 | “数量须不小于0，最多4位小数”。可回到数量栏按范围更正。[源码](../../../apps/web/src/pages/PieceworkPage.tsx#L290-L295) | 静态。待 Safari 修改原行，核对输入限制。 |
| 38 | 培训管理员编辑计划，提交后首次响应不完整或无法确认结果。 | “暂时无法确认培训计划是否保存。请先核对计划记录，确认未保存后再试。”[错误选择](../../../apps/web/src/pages/TrainingPage.tsx#L39-L44) · [保存](../../../apps/web/src/pages/TrainingPage.tsx#L228-L235) | 旧 `4c0a2852` 网页断言文字和表单保留。待核对实际页面从哪里回看记录且重复操作安全。[回执](../server-candidate-check/full-run-fba37dfe-20261211.json) · [断言](../../../apps/web/src/test/training-approval.test.tsx#L65-L84) |
| 39 | 培训计划有一笔待审批报名，管理员尝试更改报名方式。 | 服务端“还有待审批的报名，请先处理这些申请，再更改报名方式。”[规则](../../../apps/api/app/api/training.py#L319-L324) · [展示](../../../apps/web/src/pages/TrainingPage.tsx#L228-L235) | 旧 `4c0a2852` 同一网页用例模拟 409 并断言提示保留。待 Safari 处理申请后再改。[回执](../server-candidate-check/full-run-fba37dfe-20261211.json) · [断言](../../../apps/web/src/test/training-approval.test.tsx#L85-L92) |
| 40 | 培训管理员保存课程，服务器网页模拟保存后未收到完整回执。 | “暂时无法确认课程是否保存。请先核对课程记录，确认未保存后再试。”[源码](../../../apps/web/src/pages/TrainingPage.tsx#L168-L177) | 静态。已有同组计划断言，课程分支的确切回执及读取路径待验。 |
| 41 | 培训管理员保存试卷修改，服务器网页模拟保存后未收到完整回执。 | “暂时无法确认试卷修改是否保存。请先核对试卷内容，确认未保存后再试。”[源码](../../../apps/web/src/pages/TrainingPage.tsx#L552-L564) | 静态。待核对进入原试卷确认、恢复后不重复写入。 |
| 42 | 薪资专员新建方案，选“工作日天数”，让日历第一次加载失败。 | “工作日历未能读取。”旁有“重新读取”，此时不允许创建方案。[文案](../../../apps/web/src/pages/PayrollPage.tsx#L125-L129) · [按钮](../../../apps/web/src/pages/PayrollPage.tsx#L762-L770) | 本版 `68930b38` 服务器网页断言提示、禁用创建及重读后可选。待 Safari。[回执](../server-candidate-check/payroll-day-count-web-68930b38.json) · [断言](../../../apps/web/src/test/payroll-display.test.tsx#L89-L96) |
| 43 | 同一表单选择“工作日天数”，所在范围无可用日历。 | “没有可用的工作日历。请先在考勤设置中维护工作日历。”待核对仅有工资权限者能否找到负责的考勤管理员。[源码](../../../apps/web/src/pages/PayrollPage.tsx#L125-L129) | 本版网页断言名单为空时禁用创建，维护后在当前角色下的实际可用性待验。[回执](../server-candidate-check/payroll-day-count-web-68930b38.json) · [断言](../../../apps/web/src/test/payroll-display.test.tsx#L101-L105) |
| 44 | 薪资专员已选日历，另一授权账号在保存前停用或删除该日历，原表单点“创建”。 | 样例返回“这份工作日历已不可用，请重新选择。”页面若重新读取后仍含其他日历，可换选。若无日历，使用上一行提示。[创建处理](../../../apps/web/src/pages/PayrollPage.tsx#L207-L225) · [名单提示](../../../apps/web/src/pages/PayrollPage.tsx#L125-L129) | 本版网页模拟 409，断言收到具体原因及空名单提示。待实测两个正常角色会话。[回执](../server-candidate-check/payroll-day-count-web-68930b38.json) · [断言](../../../apps/web/src/test/payroll-display.test.tsx#L61-L67) · [保存行为](../../../apps/web/src/test/payroll-display.test.tsx#L96-L105) |
| 45 | 新建薪资方案，在“方案编码”输入带空格或汉字的编码并保存。 | “仅限字母数字与 - _”。能据此修改，标签“方案编码”和允许字符可结合该栏示例帮助理解。[源码](../../../apps/web/src/pages/PayrollPage.tsx#L733-L742) | 静态。待 Safari 逐字符修改并验证提示消除。 |
| 46 | 薪资专员锁定合成试算结果，让锁定函数以非 `Error` 值拒绝。 | 保底“锁定失败”，**缺少先核对任务是否锁定、再按原因处理的动作**。[源码](../../../apps/web/src/pages/PayrollPage.tsx#L423-L447) | 静态。待服务器模拟，另用正常授权账号读回原工资及税台账。 |
| 47 | 薪资专员登记逐月工资原件，服务器网页模拟收到已创建响应但读不到完整回执。 | “本次登记凭据未完整返回，请点击‘重试本次登记’核对结果。”按钮“重试本次登记”。“凭据”偏技术，页面进一步说明系统查同一次提交，便于判断如何处理。[返回说明](../../../apps/web/src/api/payroll-source-documents.ts#L31-L39) · [按钮与说明](../../../apps/web/src/components/LegacyPayrollDocumentLinks.tsx#L154-L161) | 旧 `4c0a2852` 网络处理测试断言确切错误，原 `fba37dfe` 网页失败记录保留。实际弹窗重试和不重复登记待验。[回执](../server-candidate-check/full-run-fba37dfe-20261211.json) · [断言](../../../apps/web/src/test/payroll-documents-transport.test.ts#L38-L43) |
| 48 | 审批配置管理员打开流程模板详情，审批对象选项第一次加载失败。 | “审批人员选项未读完整，请关闭后重试。”下一步有方向，需确认“关闭”是否能指到当前打开的配置区，以及重新打开能否取回名单。[源码](../../../apps/web/src/pages/FlowConfigPage.tsx#L153-L165) | 静态。待服务器模拟及 Safari 确认触发位置。 |
| 49 | 审批配置管理员新增条件分支，保留一个空条件后保存设置。 | “请填写完整的分支条件。”指向当前输入栏，但“完整”未说明缺哪一部分，需结合实际输入控件核对能否操作。[源码](../../../apps/web/src/pages/FlowConfigPage.tsx#L509-L523) | 静态。待 Safari 填正确条件并继续。 |
| 50 | 考勤管理员打开需要选择适用员工的考勤设置，让候选员工名单首次加载失败。 | “员工名单未完整加载，请重新加载后再选择员工。”[源码](../../../apps/web/src/pages/AttendanceSettingsPage.tsx#L825-L835) | 静态。待服务器模拟并核对恢复后才能选择，Safari 走对应设置表单。 |

## 当前可见的差距

- 员工列表权限浮层（21）只有拒绝原因。需要同时核对页面错误区是否给出实际求助路径，尤其是权限已变更但页面还开着的情况。
- 普通失败的保底提示（18、23、25、29、46）只报操作未完成。若该分支实际可达，验收须记录用户能否找到原单、检查是否已保存，并从原入口继续。
- 容易让读者停下来猜测的词包括“暴力破解”“无法解析”“UTF-8 CSV”“凭据”。有按钮、可复制例子或明确的操作路径可帮助辨认。审批设置的“关闭”“完整”要在实际对话框中核对所指位置。
- 现有回执体现不同版本的局部自动化测试，最新版本只有其中部分薪资方案网页样例有已归档的同版结果。尚无本表 50 项全部在同一版本经服务器及电脑 Safari 核对的结论。

## a7a69108 修正回执

本轮已修正上表列出的 02、18、21、23、25、29、43、45、46、47、48、49 项相关提示。13 份网页用例共 85 项在服务器通过，覆盖了账号锁定、回执不全先核对记录、按原申请编号重试、明确拒绝时保留业务原因等场景。表中 `68930b38` 的旧文案及旧结果保留供对照。50 项全表实操、其余差距和同版 Safari 仍待核对。 [本版服务器专项](desktop-u6-web-a7a69108.json)
