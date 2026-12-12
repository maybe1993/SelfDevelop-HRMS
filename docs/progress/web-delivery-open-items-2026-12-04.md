# 12 月 4 日网页交付原 47 项待办核对

以 `e7d37a9c` 冻结的 [原待办](project-todo.md#剩余事项) 为底，保留全部编号及原工作包。代码栏表示该提交中可查的入口。服务器和 Safari 栏只填写有回执的版本与操作。报告中的测试版本可能在独立分支构建，括号内的提交号随原回执保留。本次仅核对仓库现有资料。未找到证据的事项仍待核对。业务验收按业务负责人确认的结果登记，原 47 项数目和 `H2-04 PARTIAL` 不变。 [主计划和 Gate 4](../project-master-plan.md) · [原需求对应](remaining-requirements-map-2026-11-29.md)

## 12 月 13 日 历史工资逐月核对提速，补查确认后实际锁定

- PAY-02、SEC-01。eab8f6dc 使用同一份 1,257 个文件的清单，服务器后台两组各通过 40 项，网页 49 项通过。工资原项目、调整单和税费记录保持。员工本人及另一名员工的工资分开查看，不返回他人的明细。
- [另行补验](../testing/server-candidate-check/annual-group-final-eab8f6dc/README.md)在同版程序上增加两种演示，两组设置各通过 2 项。甲、乙分别上传两个月，或 9 月的金额来自两份不同原表。两人没有全部确认时，试算被拒绝，原草稿不变。全部确认后，11 月应发 0 元，12 月按 40,000 元减去已发 200 元锁定 39,800 元。重复锁定未重复记账。第一次没有加载成功，第二次用例误读原表对应编号，修正后重新运行两组。
- 逐月核对每组有 24 次成功读取、7 次成功提交。读取耗时中位数从 6.87 秒、0.71 秒降至 0.36 秒、0.36 秒。提交从 10.84 秒、0.92 秒降至 0.55 秒、0.61 秒。服务器同时有其他作业，这组结果仅用于判断这两个例子是否改善。多人同时操作的验收仍待完成。
- OPS-04。eab8f6dc 的 0091 旧备份已在两份独立副本升级至 0118，原工资方案保留 8 小时。历史演示资料及两代税费记录保留，临时资源已清理，日常入口未切换。
- 01:08 核对。f831c88a 正在进行整套检查，第一种后台设置进度约 29%。其后只排 eab8f6dc。这个进度仅指该组测试。尚需核对最终版全部角色和人员范围，完成同版整套检查、并发实测、Safari 和发布前检查。真实工资对账及业务签认保留至公司验收。

[服务器检查记录](../testing/server-candidate-check/historical-review-speed-20261213.json)

## 12 月 13 日 多人分开确认原表，按每日 7.5 小时核对调薪和返聘

- PAY-02、SEC-01。4c5a9fb9 的两组后台各 72 项和网页 70 项通过。甲上传 9 月 150 元，乙上传 10 月 50 元，等两人各自确认后才可用合计 200 元算薪。管理员、其他薪资专员、已确认的人均不能代替另一人确认。11 月已有系统工资，原表改为 900 元也不改变核对结果。新补 8 月原表后要重新核对。[原表怎样确认](../operations/historical-payroll-confirmation-2026-12-12.md)
- PAY-03、PAY-04。d416de54 两组后台各 21 项和网页 49 项通过。按每天 7.5 小时，调薪前后各加班一小时，分别计 120 元和 240 元，锁定应发 21,240 元。另一例同月返聘，两段月薪 8,700 元和 13,050 元，另加 360 元加班费，缴费 600 元、个税 495.30 元，实发 21,014.70 元。重复锁定或发放不会重复记税或多发工资条。员工只能看自己的一张合并工资条。
- 5694c9a8 工资页面 58 项复验通过，含旧版未通过的月份刷新、重新锁定确认和工时说明。记录分别对应各自版本，不合并计算。各版已独立复核，原整套检查结果保留。补缺原表从确认到锁定的合并样例及查询提速另行核对。
- [现场验收步骤](web-acceptance-gate-4-checklist.md)已补入，待同一版本的整套检查、全部角色核对、Safari、正式更新及业务验收。

[服务器检查记录](../testing/server-candidate-check/annual-group-and-shifted-rates-20261213.json)

## 12 月 13 日 工资方案增加每日标准工时，旧方案保留 8 小时

- PAY-03、SEC-01。薪资专员可在新工资方案中填写每日标准工时。f831c88a 在服务器两种设置下各通过 38 项。月薪 13,050 元，按 21.75 天折算，工作日加班两小时，每天 8 小时计 225 元，7.5 小时计 240 元。只读或无金额查看权限的账号不能创建方案。[设置方法和例子](../operations/scheme-daily-hours-2026-12-13.md)
- 在隔离副本中将新方案改为 6 小时，原试算无法锁定。另行登录核对已锁工资、草稿和个税记录未变。重新试算的加班费为 300 元，这一笔只试算，未再锁定。非 8 小时的返聘、年薪、病假、借调等情形继续分开核对。
- OPS-04。服务器将 0091 备份还原到两份独立副本并升级到 0118。两份副本各有 1 个旧方案，均保留 8 小时。升级最后几步核对两份副本分别保留 697、709 条原业务记录，含历史演示副本的两代税费。日常入口及原库保持不变。
- 46cd9d3c 整套检查已结束。后台两组各通过 4,731 项，网页 1,214 项通过、7 项未过，涉及重新锁定确认框 6 项及工资月份刷新 1 项。f831c88a 网页专项 30 项通过，1 项读取工时说明时不可见。5694c9a8 按实际中文按钮检查，等弹窗显示后再核对提示，结果另记。
- f831c88a 整套检查已开始。并发复测仅准备好 [0118 版检查资料](../testing/portal-capacity-latency/probe/0118/README.md)，未运行。尚未完成最新整套检查、Safari、正式发布和业务验收。

[服务器检查记录](../testing/server-candidate-check/scheme-daily-hours-20261213.json)

## 12 月 13 日 历史工资按原表上传人确认，工资权限与跨零点检查

- PAY-02 的 c37b5689 由原表上传人确认，同月优先用系统工资。服务器后台两组各 59 项、网页 63 项通过。演示年度款 40,000 元扣除已发的 150 元，本次发 39,850 元。另一例核定收回 40 元后实发 1,360 元，重复锁定没有重复收款。[核对步骤](../operations/historical-payroll-confirmation-2026-12-12.md)说明的是本版单人办理方式。
- 复核发现同一员工的补缺原表分属不同上传人时会卡住。已确定由各人分别确认本人上传的部分，全部确认后才用于算薪。还需核对更新系统工资已经覆盖的原表是否影响锁定。
- d6945c29 两组各 74 项通过。只收回薪资查看权限，六类正在保存的操作均被拦住，独立登录回查原资料未变。合同工资另核对五类拒绝。776b5f1a 的跨零点检查确认两人到期没有自动锁定，授权后只锁所选一人。这里只保留演练结果，未单独核对演练用例文件和版本是否完全相同。
- 上述为不同版本的专项检查。旧版整套检查和后续复测另记。尚未切换日常入口，也没有完成本版 Safari 操作和公司验收。

[服务器检查记录](../testing/server-candidate-check/historical-payroll-confirmation-20261213.json)

## 12 月 12 日收回查看薪资后，原表单不能继续保存

- SEC-01、PAY-02。演示账号仍有调整单或维护薪资档案权限，且工资金额可见。收回「查看薪资」时，bb23a19c 有四项操作仍可保存，涉及离职余款核定、登记年度多发款、登记归还和重新核定。4f91186f 另有工资标准和年度计划两项仍可保存。分别登录回查，确有资料改变。四项年度业务的已锁工资和税款保持不变。
- a466c352 统一核对查看、维护、金额及人员范围。修复后的服务器两组各 17 项通过，上述六项均被拒绝，独立登录确认原记录不变。完整授权后可正常办理，首份月薪的合同选择和登记也已核对。另见[角色设置](../operations/role-permissions-guide.md)。
- e1075f94 返聘、收款和申报表后台两组各 27 项通过，网页 47 项通过。各版本独立计数。23:13 核对，46cd9d3c 继续运行，唯一排在后面的整套检查为 a466c352。原 47 项编号保持不变。工资、权限、整套、Safari、正式发布及公司验收按最新版本分别登记。
- PAY-02 后续按本人和工资月份选资料。同月优先系统工资，Excel 或 CSV 只补系统没有的月份。登记的薪资专员核对后直接确认，保留旧工资。另在后续版本验证。

[服务器检查记录](../testing/server-candidate-check/salary-roles-and-history-20261212.json)

## 12 月 12 日返聘改领月薪和原垫付款的核对

- PAY-04。原工资应发 200 元，个人应缴 600 元。公司垫付 400 元，员工先归还 150 元，重算后再归还 50 元。原任期剩余 200 元，收款凭据保留。合并工资应发 30,200 元，仅扣本月个人缴费中未垫付的 200 元。无垫付款的另一例合并应发 36,666.67 元，个人缴费扣一次。只能看进度的账号看不到垫付款和原任期余额。
- c573b890 后台两组各 21 项通过，已独立核对原任期还款、重新锁定和金额隐藏。f10a22c8 后台两组各 16 项、网页 41 项通过。原 46cd9d3c 网页中工资重算有 6 项未通过，后续版本的工资重算网页 26 项已通过。原整套检查仍须单独保留结果。
- 另查年度款已发清后同月返聘改领月薪的情况。f6d7f48b 离职后原账号不能登录，检查改为返聘后本人确认原工资条。aeff66eb 确认成功，但薪资专员重算被拒。系统因本期无年度款跳过了核对原工资的步骤。现已修正该处，原工资记录仍参与核对。
- e1075f94。服务器两组各通过 1 项完整的返聘办理流程。10 月已发年度款 16,666.67 元。11 月原工资为零，个人社保和公积金分别垫付 500 元、100 元。新任期应发 8,700 元，未重复扣款。员工重新登录，原工资条仍已确认，新工资条待确认。原任期的 600 元单独核对。12 月应发 17,400 元，只扣当月缴费和个税。
- OPS-01。f10a22c8 的旧库副本升级至 0117 通过。另用演示计划确认旧列保留，新增的复核记录为空。只核对了资料保留，未验证真实签名计划的读取。23:01 再查队列，46cd9d3c 继续运行，唯一等待的整套检查为 e1075f94，和本版工资、网页专项的 1,249 份文件相同。各版结果分开记录。最新版联合检查、独立复核、Safari、正式切换及业务验收待办。

[服务器检查记录](../testing/server-candidate-check/rehire-advance-verified-20261212.json)

## 12 月 12 日原任期垫付款与合并工资条

- PAY-04。原任期公司已垫付的个人社保和公积金，在合并工资条中单列。归还和减免仍记回原任期。原任期剩余款不再从新工资扣。操作步骤见[同月返聘前，离职工资已经锁定](../operations/payroll-reopen-and-adjust-2026-12-12.md#同月返聘前离职工资已经锁定)。
- fafc2263 重锁成功后，测试误用整批发放，被系统拒绝。8796227b 改为核对整批未发出，再按人发放。员工已查到合并明细。检查误把个税台账的月份 11 当作发放次数，预期写成 1。两版均为第一组 9 项通过、1 项未通过。修正后检查月份和累计金额，不改计税。
- c573b890 网页 14 项通过、1 项未通过。弹窗中已找到金额，但检查时不可见。f10a22c8 等待明细显示后再核对两笔垫付金额，保留可见性检查。
- 22:42 上海时间核对。原 5 版仍未启动。补上垫付规则后，8af99226 的整套检查也标记跳过。当前 46cd9d3c 继续运行，下一版仅 f10a22c8，和本版工资及网页专项的 1,248 份文件相同。之前的分版检查和失败保留，后续结果另记。

[服务器检查记录](../testing/server-candidate-check/rehire-advance-queue-20261212.json)

## 12 月 12 日返聘前的调薪、计件和旧资料升级

- PAY-03、PAY-04。7c18d60c 的两组检查各通过 56 项。原任期调薪后，未确认原计划时暂停合并试算。薪资专员确认后，演示工资的原任期应发 8,833.33 元，新任期应发 30,000 元，共 38,833.33 元。原计划保留。隐藏金额的账号不能确认。网页 1b2fc224 的 17 项单独记录。
- PAY-01。1c00451c 计件工资页面 20 项通过，包含分段录入与历史明细。此前的两项失败仍按原版本留存。
- OPS-04。8af99226 两次在服务器恢复 0091 备份并升级到 0117，正式站未改动。第一次确认原表及两代演示税费记录保留，但原资料没有年度计划。第二次专门补了一份演示计划，确认旧内容保留，升级不会替薪资专员勾选复核。这份计划只用来检查升级。
- PAY-04。1f79dc86 专项第一组 9 项通过、1 项未通过，第二组未执行。离职工资已锁定，同月返聘后重算找不到原工资。复测时还要确认原记录、缴费和税额，并在员工中心核对两段明细。整套检查、Safari、正式更新和业务验收分别登记。

[服务器检查记录](../testing/server-candidate-check/prior-plan-upgrade-and-rehire-20261212.json)

## 12 月 12 日申报范围、工资重锁和测试顺序

- BIZ-02、SEC-01。1842c8cc 两组各 4 项通过并独立复核。操作人属于一部、只负责二部时，申报表只列二部员工。个税和社保各 6 项金额逐列核对。文件生成后收回权限，没有下发文件，独立登录回读确认没有新增记录。
- PAY-03、PAY-04。33bc8c79 两组各 22 项通过并复核。原任期超发 13,333.33 元，已登记待收 1,000 元。新任期发 30,000 元，未扣旧款，原工资和税款保留。原任期调薪后缺确认时暂停试算。补确认入口另做验证。
- 8af99226 使用演示工资走完重开、试算、重新锁定、导出。两组各 5 项通过。月收入由 100,000 元调为 110,000 元，预扣个税由 6,920 元变为 7,920 元。社保和公积金仍采用该版工资锁定时的明细，旧下载请求已失效，原导出记录保留。
- RULE-01。aeec9bd1 的考勤设置与申报相关网页共 46 项通过。1b2fc224 的年度计划和申报网页另有 17 项通过。计件明细和分段录入的复测另记。
- 22:13 上海时间复查，原 46cd9d3c 的整套检查仍在运行。按用户决定仅移出尚未启动整套检查的 5 个旧版本。保留旧版文件和检查记录。8af99226 排在下一位，与该版重锁导出专项的 1,248 份来源一致。原 47 项保留，455 个入口为清单总数，不能据此认定权限已全部通过。

[服务器分项和排队记录](../testing/server-candidate-check/export-and-relock-20261212.json) · [原任期核对步骤](../operations/payroll-reopen-and-adjust-2026-12-12.md) · [申报表操作说明](../operations/declaration-exports-2026-12-12.md)

## 12 月 12 日同月返聘和申报导出

以下使用演示资料。每份结果只对应表中版本，早期检查原样保留。[分版检查记录](../testing/server-candidate-check/terms-and-declarations-20261212.json)

| 待办 | 已有结果 | 还需核对 |
| --- | --- | --- |
| PAY-03、PAY-04 | 返聘后重新确认薪资，原任期待扣和退款分开。后台 efbb8bd9 两组各 103 项通过。月薪分段 3fa353fd 两组各 69 项、网页 37 项通过。年薪 8b1f05cb 两组各 45 项通过，经独立复核，两段集中款合计 36,666.67 元，个人缴费只扣一次。 | 原任期已多发和调薪后未复核计划的情况已补检查。原工资已锁定后才返聘还需另验。[分段计薪说明](../operations/payroll-reopen-and-adjust-2026-12-12.md) |
| PAY-01、PAY-04 | 分段登记计件和实际部门单价，后台 677ac7dc、57062100 分别两组各 44、65 项通过。cc29e2a2 计件、月薪、年薪同组各 44 项通过。 | 网页 efbb8bd9 通过 100 项、1 项未通过。57062100、8b1f05cb 网页检查未启动，原因是检查先使用了尚未定义的保存按钮。修正后 cc29e2a2 网页 100 项通过、2 项未通过，继续复验分段选项和历史明细。 |
| BIZ-02、SEC-01 | 个税、社保导出分开授权。411c8109 后台首组 59 通过，2 项重复登记了系统已创建的工资版本，未进入导出检查。修正后 fd86e5de 两组各 2 项通过并复核。411c8109 网页 13 项通过。 | 1842c8cc 进一步限定负责部门，增加操作人本人不属于该部门、生成中撤权及金额逐列核对。[下载说明](../operations/declaration-exports-2026-12-12.md) |
| SEC-01、RULE-01 | 29ba99be 的角色补查两组各 302 项通过。公司打卡系统负责核对，考勤管理员导入。 | 旧版角色检查未覆盖新增申报导出。打卡说明、原方案改名保留网络清单待新版网页复验。 |

整合后的完整检查、统一 Safari 操作、正式发布、真实工资核对和业务验收均需另外记录。原 47 项保留，不能将上表相加作为项目完成率。

## 12 月 12 日返聘工资与考勤宽限

- PAY-03、PAY-04。原版 `4ee17d90` 两组各 17 项，复现旧余额会扣进新工资或拦住试算。新规则要求原任期单独处理。跨月返聘的首次检查中，旧余额 250 元和 450 元的两个例子均未带入新工资。原任期收退款、重新确认薪资、只读角色及网页正在按 `efbb8bd9` 核对。同月两段工资、重叠计薪、共同项目和一张工资条仍需完成。[薪资专员操作说明](../operations/payroll-reopen-and-adjust-2026-12-12.md)
- 考勤宽限。后台 `a3e0327b` 两组各 11 项，实际迟到 8 分钟、宽限 5 分钟，记 8 分钟和 1 次异常。工资公式可用 3 分钟。[核对方法](../operations/attendance-locking-guide.md)
- 网页 `d829cd8c` 通过 140 项，3 项未通过。两项在弹窗显示完成前判断文字是否可见，另一项未保留浏览器提供的中文文件提示。修正后重新检查。
- 早期 `46cd9d3c` 后台完整检查两组各 4,731 项通过。网页仍需核对。各版结果分别留存，最新整套检查、Safari、正式发布及公司验收另列。[服务器分版记录](../testing/server-candidate-check/rehire-and-grace-20261212.json)

## 12 月 12 日工资重开和角色补查

服务器登记的业务入口从 437 个增至 452 个，随后新增工资重开时核定病假的入口，共 453 个。服务状态、就绪和版本查询另计。入口数量不代表权限验收数量。

| 事项 | 已核对 | 还需完成 |
| --- | --- | --- |
| SEC-01、SEC-02、TRAIN-02 | 工资、角色和密码两组各 151 项、网页 60 项通过。另一版绩效调动和工资回执权限两组各 16 项通过。病假、工资重开等从两组各 91 项补到另一版两组各 95 项。重锁期间调动、缩小范围和收权两组各 24 项通过。 | 继续核对新功能的分角色办理与整套权限检查。 |
| PAY-02、OPS-01、OPS-04 | 0091 备份副本升至 0115，159 张旧业务表 678 条记录一致。另一副本已有两笔演示个税历史，升级后修改、删除、清空都被拒绝。工资重开、计件重算、综合工时、计件补发和离职后计薪分版各两组，每组分别通过 21、57、35、7 项，均经独立复核。 | 补发扣回实发合计已单独核对。继续核对病假重开、年度期初、年度款及旧页面重复提交。 |
| UAT-02、UAT-03、UAT-04 | 工资窗口原 6 项失败和收权后隐藏回执共 7 项已单独通过，随后修复版 6 份网页检查共 69 项通过。[20 人和 200 人读取检查](../testing/portal-capacity-latency/baseline-6deffd8f-staged.json)的两份程序已在服务器核对。 | `46cd9d3c` 整套仍在运行。`6deffd8f` 两端专项通过，等上一版整套结束后再执行。并发耗时、Safari 操作、正式发布和业务验收另验。 |

[按工作查看权限和核对结果](../testing/permissions/payroll-relock-and-scope-20261212.md) · [修复前的 15 个入口](../testing/permissions/payroll-relock-roles-46cd9d3c.md) · [分版服务器结果](../testing/server-candidate-check/payroll-relock-and-scope-20261212.json)

### 工资和到期锁定补查

- 工资调整版 `1cce12d6` 后台两组各 110 项、网页 80 项通过，已独立复核。演示工资补发 15 元、扣回 1.25 元，人员实发和整批合计都增加 13.75 元。重开工资、病假核定、年度期初和补发扣回的后续改动已交服务器按 `2ef04f26` 同版复验。
- 考勤到期版 `776b5f1a` 的两组演练各 2 项通过。12 月 12 日 23:55 另做服务器实际跨日检查。两项证据分开保留。

### 工资重算分项复核

- 病假核定后台 `1d125375` 两组各 53 项、重复重开 `bfd25634` 两组各 22 项、网页 `c48252fb` 64 项分别通过并完成独立复核。原 `23708b22` 仍保留 4 项通过、1 项未通过的记录，问题是核对银行导出次数时误把两种角色当成相同。
- 用户已确定每笔原调整由薪资专员选择沿用或已计入新版。重开年薪工资时保留原收退款，重新计算本期及余额。逐笔确认、年薪及普通角色的新增检查已交服务器，结果按版本跟进。

### 年薪、补卡及原调整的后续检查

- `757f6387` 年薪重开两组各 8 项通过，已独立复核。保留原工资和收退款记录，次月只接续当前工资。人工核定过待扣款、重新入职后又新增待扣款的情况，仍须核对下期工资。
- `f47d3d11` 首组 3 项通过、1 项未通过。金额格式检查在上版修正。`2ef04f26` 后台首组 157 项通过、1 项未通过，网页 93 项通过、3 项未通过。第二笔调整需带入上一笔编号，窗口按标题、员工和月份区分。`24c3c2f0` 与 `51f52a5d` 的复测结果分别登记，未计作整套通过。
- 合并版本 `51f52a5d` 已交服务器，后台与网页均使用同一份 1,228 个文件的清单。旧版整套检查、实际跨日、Safari 和上线情况分开记录。

### 同一员工从考勤到工资条，原调整和发布检查

- PAY-03 的 `57c164ba` 用同一员工同一月份的外出、出差、请假、补卡、加班及豁免核对到本人签收，两种设置各 1 项通过。按人锁定后重算跳过已锁人员，出勤 585 分钟、旷工 375 分钟、加班 60 分钟。演示实发 5,910 元，另一人看不到这张工资条。前四次演示准备及月报资料不足的失败均已保留。
- PAY-04 的 `b87d30ef` 两组各 23 项、`4100647c` 两组各 15 项通过。补发和扣回逐笔选择，已计入的金额不追加。原导出批次重新锁定后，即使更换账号也不重复导出整批。实际付款另行核对。新版网页 `51f52a5d` 通过 103 项，1 项未识别带空格的关闭按钮，已修正并安排复测。
- SEC-01 和 SEC-02 的病假工资范围与密码规则专项分版各两组，每组分别 7 项、17 项通过。`57c164ba` 同版另有 25 份分角色检查在服务器运行。OPS-01、OPS-03 通用发布检查在服务器分别完成 `0ca16c3e` 的 26 项和 `c8e3def0` 的 41 项隔离演示，均通过。日常站没有切换。
- `46cd9d3c` 整套后台第一组通过 4,731 项，另一组继续。完整网页、后续同版整合、实际跨日、员工集中访问、Safari、正式发布和公司验收分别跟进。

### 重开后怎样核对原工资的补发和扣回

[薪资专员操作说明](../operations/payroll-reopen-and-adjust-2026-12-12.md) · [服务器检查记录](../testing/permissions/payroll-relock-and-scope-20261212.md) · [发布前的核对步骤](../operations/server-candidate-check-2026-12-01.md)

- PAY-03、PAY-04 的 `77a17ae1` 后台两组各 17 项，网页 27 项通过。三种处理原调整的选择分别核过实发，均不重复计算个税。切换员工、撤回权限、回执不完整时重新读取的网页检查也已通过。仍需在同版日常站用 Safari 实操。
- SEC-02 的 `150e7423` 密码规则网页 8 项通过，与此前两组各 17 项使用相同来源。SEC-01 的 25 份跨模块分角色检查另行记录。入口统计不能替代实际办理和拒绝后回查。
- OPS-01、OPS-03 的 `e7e53506` 服务器 48 项演示检查通过。完整检查已排队，先等早期两版整套任务结束，再核对指定专项结果及版本。未自动切换网站。
- 公司真实工资对账仍由业务验收安排。跨日、并发、Safari、正式发布、同版全套及业务验收各自取证。

### 工资公式和逐笔确认

- PAY-02、PAY-04 的 `babf55c5` 服务器两种设置各 13 项通过。原来只补发 15 元时，选择沿用与已计入新版的实发相差 15 元。原来还有扣回时，四种组合均已核对。原工资和原调整保留，实际付款由薪资专员确认。
- AC-03 保存和发布时检查除数、错误写法和薪资项循环引用。演示数据、公司实发工资和旧工资保护分开核对。见[公式和原调整检查记录](../testing/permissions/payroll-relock-and-scope-20261212.md)。

### 满勤、年薪和单笔扣回

- `23642aa4` 的两组工资案例各 17 项通过。单笔补发、单笔扣回和两笔同时存在的 8 种选择已核对。月薪三项合计和两名员工同一方案下全年各 12 笔工资均已独立复核。岗位工资、餐补采用演示方案固定金额，仍需核对档案取数。实际付款与公司对账另办。
- 同版公式检查两组各 161 项通过。首轮 160 项通过、1 项提示文字核对失败的记录保留。另发现有备选算法时可能漏掉错误。新版已增加检查，全部算法都算不出时提示重新试算。[薪资专员怎样核对公式](../operations/payroll-formula-check-2026-12-12.md)
- `29efd5b0` 工资网页 26 项通过、1 项未通过。切换方案后已清除旧提示，已发布方案不再显示添加按钮。空白公式的提示、表单错误标志和未提交情况另行复验。

### 工资公式和跨月计算复验

- `22d19f1c` 两种设置各 193 项通过。核对备选公式、三类加班、跨月计件价格、计时与计件合计、缴费上限和下限及累计个税。公式都算不出时会提醒核对。
- `100c91bf` 工资网页 27 项通过。已复验切换方案、空白输入和错误提示。该版整套检查仍在服务器排队，不自动更新日常网站。
- `a0dbcda3` 各 31 项通过，含个人迟到宽限、月薪 21,750 元按 21.75 天或实际 22 个班折算。上次预期漏了跨月期间的第一天加班，保留原失败，补核两天各一小时，工资程序未改。以上结果均经独立复核。[逐项核对](../testing/payroll-demo-reconciliation/acceptance-golden-case-index.md)

### 缺勤和重复算薪复查

- `995a4181` 两组各 18 项通过。核定旷工两天只扣一次，缺少两类缴费依据时保留原试算。两个登录同时试算后只有一份明细，重复锁定只登记一次个税。已独立复核。
- `57c164ba` 两组各 352 项通过，已独立复核。共有 453 个业务入口，普通角色在其中 289 个成功办理，其中 105 个还观察到无权时被明确拒绝。另 164 个没有普通角色成功记录，需按适用角色分别检查。[按模块看检查结果](../testing/permissions/role-operations-57c164ba.md)

### 工资方案换版

`f3458c41` 在新建方案时可填写版本。之前有的工资明细会统一写成第一版，本次修正新试算和重新试算的草稿。历史已锁记录保留。两组后台各 42 项、网页 67 项通过，已独立复核。原工资重开按第一版计算，新月份可选第二版。日常网站未切换。[方案版本填写说明](../operations/payroll-formula-check-2026-12-12.md)

### 更新演练和重开提示

- `f3458c41` 的备份副本升级和两轮回退演练通过，均已独立复核。原 159 张业务表的 678 条记录保持，没有自动增加角色授权。模拟故障后，旧版可查原员工和申请，新版已收附件在单独恢复后仍可读，重试没有重复保存。没有改动日常网站。
- `aeaf03f6` 的角色说明、锁定工资后提示和考勤周期说明已更新。两种设置各 66 项通过，已独立复核。普通薪资专员直接重算已锁工资被拒，重新登录确认原工资保持。新版已安排整套检查，尚未完成。[操作说明](../operations/role-permissions-guide.md)

### 个人资料、工资原件和员工中心

第二批 `22d19f1c` 的 26 份检查两组各 268 项通过。普通角色在 129 个入口成功办理，其中 54 个入口也观察到无权办理时被拒绝。本批包括员工申请、合同、个人附件、工资原件、计件和培训。不能把这批与第一批的数字相加。[分模块结果及两组原始分类](../testing/permissions/role-operations-22d19f1c.md)

`29ba99be` 两组各 20 项通过，已独立复核。两人同时为同一笔 70 元应收登记 20 元收款，另用新登录查到只保存一笔，剩余 50 元。原锁定工资、年度工资及个税记录保持。[查看核对结果](../testing/permissions/payroll-relock-and-scope-20261212.md#两个人同时登记年度款)

### 非工资权限补查

- 打卡文件再次确认、预查和查看回执前重新核对登录及负责的员工。已核对原上传人调出部门、其他管理员尝试确认和收回导入权限后原资料均保持。
- 请假单转交后，原审批人不能再查看证明，接任人和员工本人读回的原件一致，下载记录只计成功下载。与打卡文件合计两组各 37 项。
- 审批管理员调动完成后的转交和调动正在进行时的转交分开记录。前者与其他审批和导入复验两组各 45 项通过。后者的专项准备被自动安全审核拦下，尚无实测结论。

## 12 月 12 日新增检查记录

| 事项 | 新增证据 | 仍需完成 |
| --- | --- | --- |
| PAY-01、PAY-02、SEC-01 | 病假核对已接入工资草稿、试算和锁定。半天应付 25 元，原工资已计入 10 元时只补 15 元，已计入 30 元时只扣 5 元。后台两种设置各通过 16 项，网页 8 项。 [病假试算与锁定回执](../testing/payroll-demo-reconciliation/payroll-sick-trial-and-lock-8c4a890d.json) | 旧病假时段缺损、部分重叠和两个方案同时锁定已补验，两种设置各 21 项。[普通部门角色](../testing/payroll-demo-reconciliation/payroll-sick-ordinary-roles-1c18aa67.json)两种设置各 2 项通过。零差额保留独立采用记录，同版两种设置各 24 项通过。整套检查、Safari 和公司实际工资核对待做。 [零差额和角色复验](../testing/payroll-demo-reconciliation/payroll-sick-final-lock-ccb328a1.json) · [旧资料和并发复验](../testing/payroll-demo-reconciliation/payroll-sick-locked-sources-dc96317e.json) |
| PAY-01、PAY-02 | `eb67dad8` 病假按次连续跨工资期和自然年分别核对，两种服务器设置各通过 35 项。两期各自试算、核对和锁定，再读第一期确认原工资保持。 [病假时长和工资专项](../testing/payroll-demo-reconciliation/payroll-sick-duration-eb67dad8.json) | 核对薪资专员实际办理、Safari 和公司病例。 |
| PAY-02 | 重开前可按人核对原工资封存的个税依据，区分可按原记录重建、需要核对后续月份和资料有缺。两种设置各通过 14 项。另按原工资复算六项累计，缺损字段复验两种设置各 38 项通过。 [个税复算复验](../testing/payroll-demo-reconciliation/payroll-reopen-tax-rebuild-bd207626.json) · [重开个税预核对回执](../testing/payroll-demo-reconciliation/payroll-reopen-tax-readiness-dd82b4b5.json) | 登记、取消和次月试算服务器两种设置各通过 40 项。独立复核发现先算其他员工后无法补算，修复及网页另在服务器核对。继续做逐人重算、个税冲回、重新锁定和付款差额核对。 [登记及取消回执](../testing/payroll-demo-reconciliation/payroll-reopen-registration-e1ed6820.json) |
| PAY-02、SEC-01 | `178f99d2` 两种服务器设置各通过 44 项，原批处于草稿或已锁定时均可补算，原批金额保持。独立复核发现，取消一人的重开申请时可混入没有重开申请的员工。`e10ac41b` 已返回 404 拒绝混入，后台第一组 43 项通过、2 项因列表与元组比较而失败，第二组未启动，原退出 1 保留。同版网页 4 份文件共 49 项通过，独立复核发现部分有可见部门范围的角色进入工资详情时仍返回 404。 [补算回执](../testing/payroll-demo-reconciliation/payroll-reopen-supplemental-trial-178f99d2.json) · [取消和网页回执](../testing/payroll-demo-reconciliation/payroll-reopen-cancellation-e10ac41b.json) | `7053cdad` 已完成同版专项，结果见下一行。个税差额进入实际发放、重新锁定仍待验证。 |
| PAY-02、SEC-01 | `7053cdad` 后台两种设置各通过 48 项，网页 5 份文件共通过 59 项，Astra 复核通过。实际普通部门角色读取整批时返回 404，按人办理时只显示本部门员工姓名和工号，可以登记并取消重开。原工资条和个税台账逐字段核对保持，跨月税差已做内部只读核对。 [部门角色及重开专项](../testing/payroll-demo-reconciliation/payroll-reopen-department-7053cdad.json) | 实际发放、重新锁定、同版整套检查、Safari 和正式交付待核对。 |
| PAY-02、SEC-01 | `8f9169fc` 可按人重新试算普通工资，查看原金额、新金额和差额。后台两种设置各通过 14 项，网页 4 份文件共通过 48 项，Astra 独立复核通过。原锁定工资、个税记录和已发工资条在各自适用用例中保持。 [试算回执](../testing/payroll-demo-reconciliation/payroll-reopen-regular-trial-8f9169fc.json) | 保存修订草稿另在服务器检查。重新锁定、实际付款、同版整套检查、Safari 和业务验收待做。 |
| PAY-02、TRAIN-02、SEC-01 | `409e0446` 可按人保存工资修订草稿，两种服务器设置各通过 56 项，网页 52 项，Astra 独立复核通过。同一次重试回原草稿，主动保存各留一份。培训管理员自审被拒，另一位同部门管理员复核后两端均读到证书。 [草稿、病假和培训权限专项](../testing/payroll-demo-reconciliation/payroll-reopen-saved-trial-409e0446.json) | 继续核对原发放和调整记录，接入重新锁定、税账生效与付款核对。 |
| PAY-01、PAY-02 | 独立开发分支已有病假基数、工龄和地区分档。两种服务器设置各通过 7 项，其中 4 项检查病假配置。记录员工每个工资月是否已开始试算的独立检查两种设置各 18 项通过。Astra 已逐项复核两批证据。 [病假配置回执](../testing/payroll-demo-reconciliation/payroll-sick-config-c7d20bec.json) · [试算记录回执](../testing/payroll-demo-reconciliation/payroll-month-start-5e94ff27.json) · 新增病假差额、按发生日取社保参保地和只读重开资格，两种设置各通过 38 项，包含已有社保对工资的回归。 [服务器回执](../testing/payroll-demo-reconciliation/payroll-sick-and-reopen-45e2ea72.json) | 接入正常算薪、重开及重新锁定，核对角色、旧资料、原工资条和付款差额。 |
| PAY-01、PAY-02、SEC-01 | 工资设置新增地区规则和员工核定。后台同版两种设置各通过 43 项，网页 3 份检查共 49 项。另一个版本核对病假发生日、参保地及差额依据，两种设置各通过 16 项。等待中撤掉核定或金额权限，另两种设置各通过 5 项，管理员重新登录确认原记录保持。 [同版前后台](../testing/payroll-demo-reconciliation/payroll-sick-attendance-and-revision-bd8fc023.json) · [工资依据](../testing/payroll-demo-reconciliation/payroll-sick-source-basis-42014a8e.json) · [等待中撤权](../testing/payroll-demo-reconciliation/payroll-sick-waiting-role-baab245a.json) · 回执不完整时的误报已修正并单独通过 5 项。 [网页复验](../testing/payroll-demo-reconciliation/payroll-sick-save-confirmation-bafefa58.json) | 继续将病假差额接到正常工资试算及锁定。工资修订档案目前只登记待核对，需实现重算与款项核对。按同版补 Safari 和发布证据。 |
| UX-01、UAT-03 | 最新候选 13 份网页文件共 85 项服务器专项通过，涉及登录、申请、花名册、合同、社保、工资和审批提示。 [网页专项](../testing/plain-language/desktop-u6-web-a7a69108.json) | 50 条样本的 Safari 实测及整套网页验收待收齐。 |
| UAT-02、UAT-04 | 候选 `ccb328a1` 的三份专项均已通过，服务器整套检查 `combined-ccb328a1-r1` 已结束（`FAIL`）。第一组通过 4,695 项，密码设置同时保存的检查有 1 项未通过。第二组及整套网页未开始。暂停期间旧 `a7a69108` 排队作业过期，未启动，已由本版替代。 [20 人和 200 人测试准备](../testing/portal-capacity-latency/baseline-a7a69108-staged.json) | 两档并发仍需实测。同版 Safari、正式发布和业务签认待核对。 |
| OPS-01、OPS-04、PAY-02 | `43917334` 工资明细版本两组各 25 项通过。旧库副本升级至 0112 后，159 张业务表的 678 条原记录保持，6 条工资明细全部对应，其中已锁 3 条。[首次失败与复验](../testing/server-candidate-check/verified-history-and-roles-20261212.json) | 0114 需按同一版本另验。 |
| SEC-01、TRAIN-02 | `8b73ae06` 绩效与培训两组各 15 项通过。负责人调动后用原登录修改原部门成绩被拒，另一个账号读回原分数保持。两项专项均已独立复核。[核对记录](../testing/server-candidate-check/verified-history-and-roles-20261212.json) | 调动与登记同时发生的检查另验。 |
| PAY-02、SEC-01、UAT-04 | `46cd9d3c` 新增普通工资逐人重新锁定和隔月个税复算，原单保留。已启动服务器完整检查 `combined-46cd9d3c-r1`。 | 等待本版两组后台、网页、升级和独立复核。付款由薪资专员另行核对。特殊工资来源、Safari 实操、正式发布和业务验收仍待办。 |
| OPS-01、OPS-04 | 留存的 0091 正式库备份在独立副本中升级到 0109，复验退出 0。原 160 张表（含 1 张迁移标记表）中，159 张业务表的 678 条记录按原字段核对一致，含锁定工资明细、工资条、个税和角色各 3 条。0106 回填 6 条人员月份，0107 至 0109 新建的 5 张表为空。原约束、索引和人员范围已核对，临时资源已清理。首轮已升级，但核对约束表达式时因 PostgreSQL 的双引号显示差异误判而退出 1，保留原终态。 [隔离升级回执](../testing/server-candidate-check/0091-to-0109-ccb328a1.json) | 实际角色登录、Safari 和正式发布另行核对。 |
| OPS-01、OPS-04 | `7053cdad` 已将留存 0091 备份的独立副本升级到 0110。原 159 张业务表的 678 条记录一致，原工资、工资条、个税台账和角色各 3 条保持。0106 回填 6 条员工与工资月份对应记录，0110 新增权限没有自动授予角色。 [0110 隔离升级回执](../testing/server-candidate-check/0091-to-0110-7053cdad.json) | 正式切换及发布后核对另行办理。 |

## 12 月 11 日新增检查记录

| 原编号 | 新增证据 | 仍需完成 |
| --- | --- | --- |
| RULE-01 | 已接按员工和排班日期设置宽限。宽限 5 分钟时，迟到 5 分钟照实记录，迟到 8 分钟记 8 分钟并标异常。后台两种设置各通过 9 项规则与范围检查、1 项跨员工锁定检查、4 项工资实算、撤权与补卡组合检查。网页设置 9 项、月报 32 项分别通过。历史数据库副本已升级并核对旧日报及工资。[办理说明](../operations/attendance-punch-tolerance-2026-12-11.md) · [服务器后台和升级](../testing/server-candidate-check/employee-punch-tolerance-api-20261211.json) · [网页复验](../testing/server-candidate-check/employee-punch-tolerance-web-20261211.json) | 做整合版完整检查和 Safari 实操。 |
| FLOW-01 | 管理员退回提示说明并行步骤会重审、没有前一步时交回申请人。服务器后台两种设置各 3 项、页面 10 项通过。[退回专项](../testing/approval-handling/return-wording-20261211.json) | 继续整合版的 Safari 审批实操及发布核对。 |
| PAY-01 | 有工资金额查看权限的薪资专员可回看工资已记录的逐日加班倍率和调休比例。服务器核对了不足起算时间的 0 分钟、锁定后回读、金额权限以及原工资条说明。[工资明细检查](../testing/payroll-overtime-compensation/management-readback-20261211.json) | 在同版完成整套检查和 Safari 实操。其余可配置工资参数由公司明确。 |
| PERIOD-02、SEC-01 | 部门考勤管理员可在本部门发布考勤摘要，收到反馈后更正。部门只读角色独立登录读回新旧版本，两种服务器设置各通过 3 项。异议到期后，拥有全公司权限的考勤管理员按人锁定，另一员工仍在到期待办。补查拒绝后重新登录确认原历史和到期待办保持，两种设置各通过 1 项。[部门角色回执](../testing/permissions/attendance-period-department-role-20261211.json) · [异议交接回执](../testing/permissions/attendance-period-expired-handoff-20261211.json) | 继续检查其余角色，完成员工确认、到期名单和按人锁定的同版 Safari 实操。 |
| PAY-01、OPS-04 | 薪资方案支持四种工资折算方式，三种非固定方式按实际考勤周期取数，跨月离职固定工资尾款统一按 21.75 天。后台两种设置各通过 105 项，网页复验 3 项通过。另在两种设置各通过 1 项，普通薪资专员试算后因日历变化被拒绝锁定，重新登录核对原工资及税费记录保持。旧库副本升级后，原 159 张表的 678 条记录按旧字段核对一致，含 3 条锁定工资明细和 3 条个税台账。 [折算规则](../design/payroll-attendance-months.md) · [后台回执](../testing/server-candidate-check/payroll-day-count-api-2032d8e1.json) · [网页复验](../testing/server-candidate-check/payroll-day-count-web-68930b38.json) · [迁移回执](../testing/server-candidate-check/0091-to-0105-2032d8e1.json) | 新版整套已在服务器排队，前版作业结束后启动。Safari 实操及发布另行核对。 |
| PAY-02、UAT-01 | 同一演示员工的 164 小时计时、两项审核计件、工资锁定、两笔调整、发放和本人确认已串联。原实发 9,403.80 元，调整后实发 9,417.55 元。原工资依据和税费逐项核对保持，另一员工身份无法查看。相关两种服务器设置各通过 61 项。[工资回执](../testing/payroll-demo-reconciliation/server-bf68d1ab.json) | 同一正式候选的完整测试、Safari 及公司样本对账待做。 |
| SEC-05、NFR-09 | 正式站健康检查返回 200，数据库等内部服务没有单独对外开放。项目备份和恢复目录仅最高权限账号可访问。近期入口日志出现 8 条带疑似凭据内容的请求参数，后续抽查确认均在非 API 网页请求，未见于应用登录或会话接口。匹配内容未解码或导出。新版在服务器隔离验证 7 条请求，入口、静态站和后台的访问日志均未保留合成网址参数或来源页。健康检查也改用入口生成的请求编号。 [检查回执](../testing/server-candidate-check/formal-access-log-review-20261211.json) | 正式切换时核对实际日志配置，另查错误日志、历史日志和相关凭据的处置、单份备份及服务器管理登录策略。 |
| OPS-03、UAT-04 | 前一版独立网页整套测试 138 份文件、1128 项通过。旧发布检查在首页探测退出失败，复查发现把访问日志当成了首页核对值。用已修正的探测在原镜像单独复验，实际首页和五份构建产物一致，原失败回执保留。[整套网页结果与首页复验](../testing/server-candidate-check/web-full-916fe008-20261211.json) | 该结果只属于旧版网页。最新版的两端整套检查、Safari 和发布仍需同版取证。 |
| OPS-01、OPS-04 | 最新 0091 备份已恢复并在副本升级到 0103。中断和首页探测已复验。独立后台已走通两种回退，分别核对故障前未写入，以及已写入附件后切回旧版、从新版备份恢复附件。[升级](../testing/server-candidate-check/0091-to-0103-20261211/isolated-upgrade.json) · [中断](../testing/server-candidate-check/term-drill-recheck-20261211.json) · [首页探测](../testing/server-candidate-check/web-runtime-probe-20261211.json) · [两种回退](../testing/server-candidate-check/rollback-synthetic-916fe008-20261211.json) | 用整合版继续核对发布、统一 Safari 和实际环境的恢复步骤。正式切换与备份保留期另按公司确认结果办理。 |
| UX-01、HOURS-01、PERIOD-02、OPS-02 | 考勤设置已说明综合工时可结转或结清、员工确认入口，以及仍缺卡时本人何时收到提醒。后台两种设置各 61 项的专项包含这三类规则。网页 6 个文件共 52 项通过，覆盖宽限、只读与维护、综合工时、考勤确认、站内提醒和说明展示。[后台回执](../testing/payroll-demo-reconciliation/server-bf68d1ab.json) · [网页回执](../testing/server-candidate-check/attendance-workflow-copy-bf68d1ab-web.json) | 同版完整测试、Safari 和正式切换待核对。 |
| UX-01、UAT-02、UAT-03 | 计件和考勤导入提示、工资明细和共用提示的网页专项共 62 项通过。20 人数据库补测发现，历史候选的慢请求主要集中在取得可用连接的阶段，排队耗时未表现出同样的问题。[网页专项](../testing/plain-language/payroll-and-import-web-20261211.json) · [速度补测](../testing/portal-capacity-latency/asgi-matrix-20261210/db-timing-20261211.json) | 两人低负载检查已在服务器备妥，待已有整套测试完成后，先区分健康检查与新建连接，再按待办复测速度。新版服务器已备妥 20 人及 200 人两档本人申请读取。待同版镜像和服务器窗口就绪时分别实测。隔离预览已核对数据库和五份网页文件，Safari 的前台切到其他业务后自动审核拒绝继续，预览已关闭，登录和办理待实操。[新版并发准备](../testing/portal-capacity-latency/baseline-68930b38-staged.json) · [预览和收尾](../testing/server-candidate-check/safari-targeted-preview-37ae50ff.json) · [前一版预览](../testing/server-candidate-check/safari-targeted-preview-278f577f.json) |

新备妥可逐项签认的桌面网页验收表，沿用原 AC-01 至 AC-09 和 U1–U10，并记录各版证据、公司样本与签认栏。 [网页交付验收表](web-acceptance-gate-4-checklist.md)

- 当前后端候选两种设置各通过 19 项普通角色检查。已核对的 437 个登记入口与实际角色用例分别记录。 [角色专项](../testing/permissions/current-role-checks-2032d8e1.json) · [入口清单](../testing/permissions/current-api-route-inventory-2032d8e1.json)
- 个人宽限和三次迟到的演示试算在两种后台设置下各通过 13 项。更改异常宽限后，三次实际迟到时长记录及原试算金额保持。另核对了部门权限、撤权后的独立登录和已有锁定工资。 [服务器回执](../testing/payroll-demo-reconciliation/pay-g03-and-punch-tolerance-2032d8e1.json)
- 前版 `combined-916fe008-r1` 的两组完整后台测试各通过 4,584 项，网页 138 份文件共通过 1,128 项。发布脚本的 `web-runtime-probe` 阶段失败，整套作业退出 1，清理通过，原终态保留为 `FAIL`（SHA-256 `f5e9aa840f556e15b8445aeb19c66d64d72741a49f05f30eebe8f508217d5f03`）。同源旧镜像已有改进探测的独立复验回执。 [原资源调整](../testing/server-candidate-check/older-full-916fe008-resource-adjustment-20261211.json) · [两组后台结果](../testing/server-candidate-check/916fe008-backend-two-settings-20261212.json) · [旧镜像独立复验](../testing/server-candidate-check/web-full-916fe008-20261211.json)
- 0105 的 Safari 合成脚本已在服务器核验，尚未启动测试站。主分支和交付开发分支的可追溯历史未发现指定凭据特征。 [Safari 准备](../testing/server-candidate-check/safari-0105-staged-68930b38.json) · [Git 核对范围](../testing/server-candidate-check/git-credential-pattern-history-20261211.json)

## 网页提示与新确认的工资规则

- 网页提示修正通过服务器 13 份用例共 85 项。申请、入职、合同、参保和工资锁定结果不明确时，页面指向原业务记录；明确拒绝继续显示具体原因。新版整套替换尚未启动的排队候选，前版整套原进程继续。 [网页及排队回执](../testing/plain-language/desktop-u6-web-a7a69108.json) · [Safari 准备](../testing/server-candidate-check/safari-0105-staged-a7a69108.json) · [并发准备](../testing/portal-capacity-latency/baseline-a7a69108-staged.json)
- 薪资专员按病假当天参保地取规则。工龄和基数由薪资专员核定，HR 可按单次连续、自然年累计或不按时长分档。按净排班内的病假占比折算，原方案已经计入时只处理差额。已锁工资按人重开，只处理下月尚未开始试算的员工；保留原付款和工资条，新金额由薪资专员核对。两项已进入独立工作区开发。 [病假工资方案](../design/sick-leave-pay-2026-12-11.md) · [按人重开方案](../design/payroll-reopen-by-employee-2026-12-11.md)
- 同版工资锁定、税务累计和调整单补验在服务器两种设置各通过 12 项，其中实测了重复锁定只累计一次。已锁成功后再重开仍在实现。 [工资补验](../testing/payroll-demo-reconciliation/payroll-golden-tax-lock-2032d8e1.json)

## 交付基线与优先事项

- **已发布与待发布。** 正式入口的最新归档是 `28148672` / `0091`，8080 沿用原业务库，18091 已停。发布回执中的 Safari 只读操作是管理员查看花名册、员工查看本人申请。`28148672` 后台完整首组 4,245 项通过、9 项失败。`bc72e759` 首组 4,261 项通过、12 项失败，后者的 12 项在 `eef31ca3` 两设置专项通过。`35fb7e9d` 的完整检查有启动记录，冻结点未见同版最终回执。`0091→0100` 的恢复升级是在副本上完成，原 159 张业务表、670 条记录逐字段一致。待交付版在发布前仍须核对同一冻结版本的完整结果、Safari 操作、升级和发布后读回。 [正式切换记录](../testing/single-site-cleanup/README.md) · [完整检查记录](project-todo.md#12-月-4-日服务器检查和计件定价) · [升级回执](../testing/server-candidate-check/0091-to-0100/migration-verification.json)
- **先补仍有缺口的功能。** `RULE-01` 已可按分组默认班次手工补排，排班仍由管理员安排。海外分组已确认按当地时间计算，时区分组、打卡来源和日报需接续验证。`PAY-01` 已接部分按日倍率和工资依据，统一发布及其余参数的生效范围还需核对。`EXT-01` 借调员工已能从指定班次中申请调整；非借调日期由负责该员工的考勤管理员提出调班。 [考勤能力清单](../../apps/api/app/services/attendance_capabilities.py) · [加班补偿记录](../testing/payroll-overtime-compensation/README.md) · [借调记录](../testing/secondments/README.md)
- **优先复验有结账或权限影响的流程。** 同版检查跨角色保存与收权、原工资锁定后的调整、银行代发整批范围、导入后对账、综合工时进入工资和考勤反馈后锁定。原有专项分别保留。`e7d37a9c` 本身增加的银行整批/部分范围/未锁工资网页对照，在冻结点只有代码证据。 [权限入口索引](../testing/permissions/normal-business-role-results.md) · [计件与工资调整](../testing/piecework-prices/README.md) · [银行网页用例](../../apps/web/src/test/payroll-payslip-issue.test.tsx)
- **性能、真实对账和最终验收。** 5,000 人完整月算薪与 10 万、20 万行文件已有实测。员工中心在多人同时访问时仍未达到 P95 500 ms。公司真实考勤与工资样本、实际外部打卡系统和历史请假余额需各自核对。Gate 4 等业务负责人逐项确认并记录。 [规模记录](../testing/payroll-scale-5000/README.md) · [员工中心实测](../testing/portal-capacity-latency/README.md) · [Gate 4](../project-master-plan.md)

## 海外考勤和工资的追加核对

| 项目 | 本次进展 | 还需完成 |
| --- | --- | --- |
| 员工调组 | 考勤管理员按生效排班日登记分组时区。前一天开始的夜班整班沿用原时区。[分组设置服务器回执](../testing/group-timezones/history-source-557eb847.json) | 固定班、夏令时和锁定保护两组各通过 44 项。全天 7 小时 59 分 40 秒记 479 分钟。海外请假等组合和工资验收继续。[整分钟与锁定回执](../testing/group-timezones/whole-minutes-f6fdf19f.json) |
| 打卡导入与对账 | 设备、小文件、大文件和对账在 `50ce0d5f` 两种服务器设置下各通过 26 项。同样显示凌晨 1:30 的卡能按实际时刻区分。网页设置、导入、对账在 `310f34f3` 通过 33 项。[导入与对账](../testing/group-timezones/device-files-reconcile-50ce0d5f.json) · [网页检查](../testing/group-timezones/source-and-reconcile-web-310f34f3.json) | 海外来源的大批量耗时、员工和管理员 Safari 操作、公司设备原清单核对。 |
| 调薪当月的加班费 | 已修复年薪员工月中调薪后，工资试算和锁定取用时薪不一致的问题。两处都按加班发生日核对。 | 两种服务器设置各通过 43 项组合检查，包括 258.62 元和 475 元两例，以及锁定后独立登录核对。公司样本留待业务验收。[服务器回执](../testing/group-timezones/payroll-and-portal-814662dc.json) |
| 员工中心 | 本人申请列表复用登录时已核实的员工关联，减少一次重复查询。 | 复验本人和他人的资料范围，并在相同服务器负载下计时。 |

## 页面、权限和基础资料

| 原编号／工作包 | 代码与服务器证据 | Safari 和正式发布 | 业务验收与下一步 |
| --- | --- | --- | --- |
| UX-01／本轮 | [页面和共用组件](../../apps/web/src/pages) 已分批改用实际职责称呼。`96d25fd` 主程序原称呼检索为 0，旧 R3 网页 50 文件 406 项。 [文字回执](../testing/plain-language/role-wording-web-20261201.json) · [R3 记录](../testing/plain-language/README.md) | 早期版本已做管理员、员工文字场景及正式复读。`e7d37a9c` 后续新表单仍待统一核对。 [旧批交付](../operations/plain-language-2026-11-27.md) | 请实际使用页面的 HR 和员工确认能理解提示及下一步操作，尤其核对工资、导入、旧申请和撤权后的提示。 |
| DOC-01／H0-04 | 原 47 编号已对应代码、工作包及原 FR。部分旧追溯文字早于新实现，核对时以有版本的证据为准。 [证据索引](todo-evidence-index-2026-11-28.md) · [需求矩阵](../requirements/traceability-matrix.md) | 文档通过回执追溯具体 Safari 与发布批次，`28148672` 单站切换单列。 [单站记录](../testing/single-site-cleanup/README.md) | 逐条补原 FR、交付物与用户意见，Gate 4 仍待签认。 |
| SEC-01／HS-01 | [角色接口](../../apps/api/app/api/rbac.py) 与 [人员范围](../../apps/api/app/services/employee_access.py) 已接。`eecd4e26` 枚举 325 个入口，角色及部门两设置各 72 项，基准 344 个入口按版本登记，`94ed92bc` 调班快照计入 349 个。合同原件合并候选两组各 15 项、网页 17 项；`e7d37a9c` 还有银行范围和附件撤权检查代码。 [角色回执](../testing/permissions/normal-role-checks-20261202/README.md) · [合同原件](../testing/contract-originals-and-roster/README.md) · [逐入口索引](../testing/permissions/normal-business-role-results.md) · [调班快照](../testing/schedule-change-approval/route-comparison-94ed92bc.json) | 11 月角色版曾经 Safari 实操授权、撤权并正式复读。0091 只读登录已确认。同版整合的工资、附件、审批保存和各角色覆盖待验。 [历史发布](../operations/role-system-2026-11-27.md) | 核对各实际职责及本人、部门、全公司范围。拒绝保存后换独立登录回查原记录、待办与工资。 |
| SEC-02／HS-02 | [登录及改密入口](../../apps/api/app/api/auth.py) 已有首次改密。冻结代码另含 [公司密码规则](../../apps/api/app/services/password_policy.py) 与 `0099`，升级副本覆盖该迁移。 [副本结果](../testing/server-candidate-check/0091-to-0100/migration-verification.json) | 0073 合成员工在 Safari 改密并用新密码登录，旧登录及旧密码失效。`0099` 新设置的整合 Safari 和正式发布待验。 [原实操](../testing/auth-sessions/sec02-safari-0073.json) | 核对实际账号策略及管理员更新规则后新旧口令的办理边界。 |
| SEC-03／HS-03 | [外部报送鉴权](../../apps/api/app/services/external_import_auth.py)、导入与 [双侧对账](../../apps/api/app/services/punch_reconciliation.py) 已接。`1355e770` 后台两设置各 91 项，`355661c8` 网页 65 项，能查系统缺少、外部缺少和不同内容。 [对账回执](../testing/attendance-import-reconciliation/README.md) | 早期 `hs03-a8ab3c3-r1` 部署过入口，正式设备报送当时关闭。Safari 实操对象为演示 CSV，新对账页待实操及后续发布。 [旧批范围](../operations/hs03-external-import-2026-10-29.md) | 选定公司打卡系统及脱敏资料，核对来源、重放、补报、错误回执与双方记录。硬件协议留在原排除范围。 |
| SEC-04／HS-05 | [工资锁定与个税](../../apps/api/app/api/payroll.py) 有真实并发。`684ce64` R5 完整两设置各 2,162 项，另各 7 项并记录 6 次实际等待，验证只累计一次、过期资料拒绝和回滚。 [单独并发](../testing/settings-reference-scope/r5/payroll-concurrency-verification.json) | R5 已正式发过，Safari 双账号核的是配置和读回，并发由服务器验证。新计件、调整及银行代发候选还需同版组合验证。 [发布回执](../testing/settings-reference-scope/r5/current-verification.json) | 用公司批准的个税、补发和退回样本核对，按真实权限演练锁定竞态。 |
| SEC-05／H0-04 | [部署脚本](../../infra/scripts/deploy.sh) 与 `684ce64` R5 检查确认受限目录及服务端口。后续切站核对旧监听关闭和启动策略。 [主机回执](../testing/settings-reference-scope/r5/host-protection-summary.json) · [统一站证据](../testing/single-site-cleanup/single-entry-verification.json) | 0091 Safari 已从正式地址只读登录。已核对 `64d7ba57` 的 4,125 个已跟踪文件，未发现私钥正文、常见 GitHub 等服务令牌的特征或常见凭据文件名；`.env`、本地口令说明和常见私钥文件名已设为忽略。此项只检查当前提交的指定特征，历史版本、密码有效性和账号策略仍待核对。 | 核对历史暴露凭据是否失效、备份访问人和正式登录政策，保留去敏回执。 |

## 考勤、申请与额度

| 原编号／工作包 | 代码与服务器证据 | Safari 和正式发布 | 业务验收与下一步 |
| --- | --- | --- | --- |
| ATT-01／H1-00/D2 | [期间锁定](../../apps/api/app/api/attendance_locks.py) 按人跳过已锁日期，另有缺卡核定旷工。`1ba7571a` 两设置完整各 2,073 项。`a1b1e570` 补离职历史考勤、工资和账号。 [锁定证据](../testing/attendance-lock-skip/release-verification.json) · [离职专项](../testing/resignation-two-dates/server-checks.json) | `1ba7571a` 隔离 Safari 和当批正式只读有证，新组合随整合版待联测。 | 以公司缺卡、补卡、请假与离职前历史日期逐项验算。正式保留的 213 份待重算日报须单独核对。 |
| REQ-01／H1-01/H3-03 | [申请校验](../../apps/api/app/services/request_contract.py) 已接转正、调动、离职双日期、合同、调薪，培训和参保有各自入口。`32d6c37` 核对转正调动生效及旧申请，`707cddf` 人事网页共 24 项。 [人事证据](../testing/personnel-effective-dates/README.md) · [参保证据](../testing/insurance-approval/README.md) · [培训报名](../testing/training-reservations/README.md) | 0062 有培训、未来调动及取消实操；0063 离职双日期站点只实测登录错误文字，离职申请提交、办理及本人读回仍待验。原七类申请在同版的逐类 Safari 和正式读回待核。 [生效日实操](../testing/personnel-effective-dates/safari/README.md) · [离职实操](../testing/resignation-two-dates/safari/README.md) | 逐类核对必填内容、谁可提交、退回重提、重复提交和生效后的员工回看。 |
| LEAVE-01／H1-03 | [证明入口](../../apps/api/app/api/leave_proofs.py) 与假别规则已接。`aca95369`、`68ea1dae` 两设置分别各 8、10 项，原件逐字节、审批时有效和撤权后拒绝均有证；调休和半小时普通假别另见 `d230023`。 [证明与范围](../testing/leave-proofs/README.md) · [额度规则](../testing/compensatory-leave/README.md) | 0072 调休设置、0073 证明与上传确认已分别在独立站 Safari 核对。当前合并版的正式逐场景读回待验。 [证明实操](../testing/leave-proofs/safari-0073/web-confirm/README.md) | 核对公司假别适用人、证明权限、透支、期限和特殊来源。 |
| LEAVE-02／H1-03 | [额度核对服务](../../apps/api/app/services/leave_reconciliation.py) 和 `quota-c7175a3-r3` 已有新申请预占、使用及结束释放。 [额度原发布](../operations/leave-quota-2026-10-30.md) | 0020 额度方案有演示 Safari 和历史正式部署；正式旧额度逐笔核对未见结论。 | HR 按年度、员工和真实原申请核对历史已用值及来源，确定更正办法。 |
| FLOW-01／H1-02 | [流程引擎](../../apps/api/app/services/approval_runtime.py) 与 [画布](../../apps/api/app/services/approval_canvas_layout.py) 支持分支、会签、或签及退回。0076 与 `cf988056` 画布有专项，后续新通知与抄送、当前审批人超时提醒另有回执。 [画布与检查清单](../testing/approval-canvas/README.md) · [通知和抄送](../testing/approval-inbox/README.md) · [超时提醒](../testing/flow-due-reminders/README.md) | 0079 有员工加班退回、改错、重提和重审的 Safari 记录。通知、逐步填写及新提醒在同一候选的完整实操和正式发布仍需核对。 [原实操条目](project-todo.md#剩余事项) | 公司发布所需模板后走分支汇合、无人节点接手、实际通知、逐步填写、重复及老单保持。 |
| SHIFT-01／H2-01 | [班次定义](../../apps/api/app/services/shift_definition.py) 支持弹性、不定时与免打卡。`ee97fa03` 两组各 8 个工作流，`05346ca8` 核对整合后台及网页。 [组合证据](../testing/attendance/flexible-shift-workflows-20261202/README.md) | 0075 独立站确有上述班次的 Safari 实操。当前正式单站回执没有逐班重验。 [独立实操](../testing/attendance/irregular-shift-0075/safari-demo-results.json) | 用公司真实排班核对跨夜、午休、缺卡、豁免、批准加班和与工资的连接。 |
| RULE-01／H2-01 | [能力说明](../../apps/api/app/services/attendance_capabilities.py) 仍列自动选班、分组时区及待接参数。`80209826` 的手工分组默认补排后台两组各 87 项、网页 72 项。 [手工补排回执](../testing/schedule-group-defaults/README.md) | 手工补排有服务器证据。未见全套参数生效的 Safari 及同版正式验收。 | 海外分组按生效排班日整班采用同一时区。约定工时与实际经过时长分别计算。打卡按来源配置当地时间、北京时间或带偏移时间。[海外考勤规则](../design/overseas-attendance-time-2026-12-04.md)。未排班时由管理员补排。 |
| PUNCH-01／H2-01 | [导入](../../apps/api/app/services/punch_import.py) 和 [对账](../../apps/api/app/services/punch_reconciliation.py) 已接。`0ae7132d` 两组各 63 项、网页 57 项，10 万与 20 万行另有回执；最终小文件跨范围整批检查已收录。 [服务器回执](../testing/punch-files/safari-0085/README.md) | 0085 Safari 实操 5,001 行、重选同回执、越界和只读拦截。较早两行样本在保存拦截，原结果留存；后来小文件预查同样拦截。新差异页待整合 Safari 及正式发布。 | 公司打卡系统负责办公网络核验。真实文件联调按 SEC-03 继续，定位及拍照另属移动范围。 |
| OT-01／H2-02 | [加班执行](../../apps/api/app/services/overtime_execution.py) 已接仅按审批、审批与打卡取较短值，分别扣班次与休息。`fe95c5bb` 两设置各 141 项，`2ea7a104` 网页 51 项。 [计时回执](../testing/overtime-execution/duration-methods/README.md) | 已列 0091 统一站交付范围，发布专项与只读均有证。新计时方式在同版 Safari 的逐类操作待核对。 [统一站专项](../testing/single-site-cleanup/api-check.json) | 让考勤管理员按公司工作日、休息日、跨夜和缺侧卡样本分别对账。 |
| OT-02／H2-02/H3-01 | [补偿计算](../../apps/api/app/services/overtime_execution.py) 按发生当天版本与倍率处理。`efce857` 两组各 42 项含锁工资后改为调休、改为加班费的两个方向。 [补偿回执](../testing/payroll-overtime-compensation/server-run-3.json) | 0072 调休流程有历史 Safari，定义倍率到工资的同版 Safari 及新版正式业务回读待补。 [调休实操](../testing/compensatory-leave/safari-0072/README.md) | 核对发薪、转余额和既有已锁工资。每段加班只采用一种补偿。 |
| OT-03／H2-02 | [上限规则](../../apps/api/app/services/overtime_cap.py) 在申请和最终批准都核对周、月上限，已批准与实际重合部分只计一次。`51a42dcf` 两组各 81 项、网页 25 项。 [服务器回执](../testing/overtime-calendar-limits/README.md) | 旧周期上限有分批交付。周、月上限的同版 Safari 及专项正式读回待核。 [旧周期发布](../operations/overtime-cap-enforcement-2026-11-16.md) | 核对公司两种周期的限制、超额提示和撤回释放。 |
| MAKEUP-01／H2-03 | [审批完成与选卡](../../apps/api/app/services/makeup_completion.py) 已接单侧、双侧和原卡更正。0083 同应用使用另一审批人复验，两个设置各 13 项，原把本人作审批人的 5 项失败另存。 [补卡复验](../testing/makeup-independent-reviewer/README.md) | 11 月批次正式 Safari 打开补卡、规则和员工申请，正式操作只读。最新公司组合还需整合 Safari 与正式复验。 [旧批证据](../operations/makeup-transactions-2026-11-06.md) | 提供公司样本，核对设备后补卡、撤销、锁定、重新计算和工资采用。 |
| OUT-01／H2-04 | [公出出勤](../../apps/api/app/services/public_attendance_execution.py) 接日报、异常、月报、员工和工资。`435e31e8` 两组各 2,042 完整、251 专项；后续 607 份来源候选两组各 219 项含跨月组合。 [发布回执](../testing/public-attendance/release-verification.json) · [后续整合](../testing/parallel-checks/20261201-r1/README.md) | 0048 批次已部署，隔离 Safari 与正式双账号只读有证。新跨年、多人、工资链在统一版待重验。 | 以真实外出、出差、请假和单侧卡核对出勤分钟、异常与工资。 |
| OUT-02／H2-04 | [逐用途选卡](../../apps/api/app/services/public_attendance_day.py) 已按明确跨天归属、批准与卡交集处理。旧 `15f67138` 检查明确归属、缺卡和相邻排班。 [边界回执](../testing/outing-punch-overlap-boundary/verification.json) | `15f67138` Safari 三人九个人日属限定范围，正式仍当时 `214cc56` / `0042`。当批只读复查有证，当前原生跨夜、多人及新正式版待核。 [操作证据](../operations/outing-punch-overlap-boundary-2026-11-23.md) | 跨夜、需卡、休息班和跨月跨年各核对一份实际样本。 |
| OUT-03／H2-04 | [两类公出合并](../../apps/api/app/services/public_attendance_intervals.py) 已接同人同日。原 598/607 来源含跨月和请假豁免组合，重叠不重复计时。 [整合证据](../testing/parallel-checks/20261201-r1/README.md) | 隔离 Safari 采用 `9a41355` 网页和 `58b4e33` 后台，读回两日公出重叠只计一次以及日报、月报和工资一致。0048 同批正式只读有证。 [公出原批](../testing/public-attendance/native-isolated.json) | 核对多人、请假豁免及旧单列统计和出勤计算的不同口径。 |
| EXEMPT-01／H2-04/H3 | [处理后考勤](../../apps/api/app/services/exempt_attendance_result.py) 用于新试算。`f008270e` 两设置完整各 1,910、专项各 140，后续 607 来源补跨月组合。 [原发布回执](../testing/exempt-payroll/release-verification.json) · [后续组合](../testing/parallel-checks/20261201-r1/README.md) | 原 R11 Safari 核对合成工资 9,600/9,000/600、启停和员工回看，正式只读有证。整合版最终工资组合仍待验。 [原实操](../testing/exempt-payroll/native-final-check.json) | 按公司真实假别和豁免规则逐笔核出应发，保留已锁工资及原请假额度。 |
| SCHED-01／H2-04 | [排班](../../apps/api/app/api/attendance_schedule.py) 已接调班审批、周及周期上限。`48f774a6` 两组各 144 项核查强制工时，`94ed92bc` 另验审批角色。 [工时限制](../testing/schedule-hours-limits/README.md) · [审批回执](../testing/schedule-change-approval/api-94ed92bc.json) | 0084 `94ed92bc` 独立站四角色 Safari 核对原班、审批、解锁与员工回读。正式 0091 只有统一入口只读；当前新版强制工时全场景待复验。 [独立实操](../testing/schedule-change-approval/README.md) | 确认只提醒／禁止保存范围和上限，按公司周、周期和多班场景验收。 |
| CAL-01／H2-04 | [日历限制](../../apps/api/app/services/schedule_calendar.py) 可手工维护节假日及调休性质并限制排班。`calendar-b5b6beb-r1` 完整、专项及写入保护有证。 [交付原件](../operations/schedule-calendar-restriction-2026-11-12.md) | 该批隔离 Safari 已预览、保存、启用和停止，正式双账号只读有证。统一候选的新文字和公司实际日期仍需核对。 | 由公司确认年度节假日和调休表；自动同步及自动排班按原范围另议。 |
| PERIOD-01／H2-04 | [按员工指定工资考勤期](../../apps/api/app/api/payroll_attendance_periods.py) 已接。0074 两组各 8 项含三个排班日固定尾款 3,200 元与加班费 375 元。`1d02890b` 设置页 40 项。 [后台读回](../testing/payroll-attendance-periods/0074/server-checks.json) · [网页回执](../testing/payroll-attendance-periods/0074/工资月份表单修复.json) | 0074 独立站 Safari 已逐人保存三份考勤安排、试算并核对两人锁定。当前统一候选需补公司期间与已发回读。 [Safari 记录](../testing/payroll-attendance-periods/0074/Safari实操.md) · [独立部署](../testing/payroll-attendance-periods/0074/独立站发布核对.json) | 核对公司工资归属、非自然月、最后工作日和历史已发工资；按实际生产月份取计件价另见 PAY-02。 |
| PERIOD-02／H2-04/H4-02 | [确认、反馈与按人锁定](../../apps/api/app/api/attendance_period_review.py) 已接。`00d387d7` 两组各 55 项，`ddd793a5` 有网页复验。 [专项回执](../testing/attendance-period-review/README.md) | 0091 迁移与统一站专项有据；没有完整记录证明员工确认、反馈、到期和管理员锁定均在当前同版 Safari 操作。 | 用考勤管理员与员工核对到期名单、有异议人员处理及管理员按人锁定。未启用自动锁定不能算功能已验。 |
| HOURS-01／H2-05 | [工时结算与工资采用](../../apps/api/app/services/comprehensive_hours_settlement.py) 已接。`1bd6d192` 查询各 35 项，`986897cb` 结算各 73 项，`56ca3700` 确认页 4 项。 [工时核对](../testing/comprehensive-hours/README.md) | 0091 统一站专项覆盖相关功能，整合 Safari 与当前业务回读待做。 [统一站后台](../testing/single-site-cleanup/api-check.json) | 按公司规则核对历史欠时、下期承接、余额不足及工资只使用一次。 |
| COMP-01／H2-05 | [额度与来源](../../apps/api/app/services/leave_quota.py) 已接预留、扣减、释放、跨期到期。`d230023` 两组各 61 项核对先后转入沿用不同期限。 [服务及版本](../testing/compensatory-leave/README.md) | 0072 独立 Safari 已显示期限、员工假别目录及相关办理。统一候选的完整台账和正式业务核对待做。 [Safari 证据](../testing/compensatory-leave/safari-0072/README.md) | 回查原加班转入、余额占用释放、过期与下期承接，核对已锁工资。 |

## 工资及其他业务资料

| 原编号／工作包 | 代码与服务器证据 | Safari 和正式发布 | 业务验收与下一步 |
| --- | --- | --- | --- |
| PAY-01／H3-01 | [21.75 折算](../../apps/api/app/services/payroll_basis.py) 和 [工资输入](../../apps/api/app/services/payroll_inputs.py) 已有基础。`efce857` 覆盖按日倍率及原锁定工资；仍需逐条核查各实际计算入口是否都采用应有的发布参数。 [倍率与旧工资](../testing/payroll-overtime-compensation/README.md) | 既往分批工资功能已发布。未见整套工资参数从发布到正式回读的同版 Safari 结论。 | 由公司确认可调整参数，核对新版本按生效日应用、历史结果保留和 21.75 单基数。 |
| PAY-02／H3-02 | [工资计算](../../apps/api/app/api/payroll.py) 与 [计件单价](../../apps/api/app/api/piecework_prices.py) 已接。`a6adf068` 有计时、计件和混合演示对账。`5212704c` 计件、跨月及原期补录两组各 96 项，`6a4a6267` 工资调整等各 15 项，`726f5f61` 工资相关网页 58 项。旧期初逐月来源、年度台账和历史原件分别有子项目。 [演示工资](../testing/payroll-demo-reconciliation/README.md) · [计件与调整](../testing/piecework-prices/README.md) · [年度及原件](../testing/salary-profiles/README.md) | 0050 的旧计件录入和已锁工资保留有 Safari 及原发布。新的定价、跨月导入、补扣款、收款账号和代发须在同一候选联测；0100 副本升级已有回执。 [旧计件交付](../operations/piecework-payroll-2026-11-29.md) · [新升级演练](../testing/server-candidate-check/0091-to-0100/migration-verification.json) | 公司以同一期间的考勤、薪资、个税、社保及调整样本逐项核对月薪、年薪、计时、计件和混合。确认旧期初逐月出处、跨年发放与收退款。银行真实对接另属原排除范围。 |
| PAY-03／H1-04/H3-02 | [考勤到工资](../../apps/api/app/services/absence_payroll.py) 和公出、豁免采用已接。`435e31e8` 的日报月报至试算锁定和本人回读有专门记录；旧工资及原请假额度另核。 [发布证据](../testing/public-attendance/release-verification.json) · [豁免资料保持](../testing/exempt-payroll/old-wages-preserved.json) | 对应批次有隔离 Safari 及正式只读。最新公司组合的审批、结账、发放、查看仍需同版操作。 | 核对请假、加班、补卡、公出和豁免组织成同一个人的结账及工资条。 |
| PAY-04／W15/H3-04 | [工资条入口](../../apps/api/app/api/payroll.py) 已有非零个税中文说明。`9dccb17e` 旧交付后台各 1,894、网页 450。`7ce5e10a` 员工端另做 6 项，核对原实发、调整后实发与逐笔说明。 [个税交付](../testing/payroll-tax-final/release-verification.json) · [调整后工资条](../testing/piecework-prices/employee-web-7ce5e10a.json) | 旧个税说明及正式本人只读有 Safari。逐笔调整的新页面和员工确认在统一候选仍待实操。 | 请薪资专员和员工按公司样本复核原工资、补扣款、实发变化、说明与本人可见范围。 |
| BIZ-01／H3-03 | [审批生效](../../apps/api/app/services/personnel_approval_effects.py) 接转正、调动、离职、合同、调薪；参保由 HR 办理，培训已有批准后转正式报名。`32d6c37` 生效日、`a1b1e570` 离职、合同与调薪另有专项。 [生效日](../testing/personnel-effective-dates/README.md) · [离职](../testing/resignation-two-dates/README.md) · [合同](../testing/contract-approval/README.md) · [调薪](../testing/salary-adjust-approval/README.md) | 0062 培训、调动有 Safari。0063 离职独立站仅核到登录错误文字，离职提交、办理和本人读回待验。当前合并版各类批准后写入资料与正式核对未齐。 [离职浏览器记录](../testing/resignation-two-dates/safari/README.md) | 逐类验申请、批准、写入结果、取消、提醒和原业务记录保留。 |
| BIZ-02／H3-04 | [花名册](../../apps/web/src/pages/HrRosterPage.tsx)、[原合同附件](../../apps/api/app/api/contract_attachments.py) 与商业保险均有后续实现。`659a2b49` 商业保险、合同原件与花名册各自有服务器回执，`a8d80e36` 建档及调薪网页 21 项。旧追溯表中未实现附件的描述早于这些证据。 [保险](../testing/commercial-coverage/README.md) · [合同原件和花名册](../testing/contract-originals-and-roster/README.md) · [建档调薪](../testing/hire-and-salary-entry/README.md) | 0091 正式 Safari 打开花名册与员工申请，早期分项已发布。新版附件、账号撤权和导出后的整合 Safari 与正式复验待齐。 | 按原 FR 再核附件、档案、各类导出、社保、公积金、补充福利和员工入口，保留尚缺的条目。 |

## 运行、规模及业务验收

| 原编号／工作包 | 代码与服务器证据 | Safari 和正式发布 | 业务验收与下一步 |
| --- | --- | --- | --- |
| OPS-01／H4-01/HS-04 | [发布脚本](../../infra/scripts/deploy.sh)、统一站回退准备及 0091→0100 的隔离升级已留档。候选检查规程另列构建、迁移、健康、异常退出等失败对照，冻结点未见全部演练通过的汇总。 [回退准备](../testing/single-site-cleanup/rollback-readiness.json) · [检查规程](../testing/server-candidate-check/README.md) | 0091 正式切换有回读，旧版恢复方法已登记。0100 的副本结果已出，新发布及发布失败后恢复仍待该次记录。 | 列明允许回退的版本、业务写入冻结条件和恢复目标，按实际失败场景演练后交付。 |
| OPS-02／H4-02 | [审批到期提醒](../../apps/api/app/services/approval_due_reminders.py)、合同、培训、缺卡及未来人事生效已接。`f0372d23` 综合提醒有证，`ab42099a` 两组各 55，`3cc18e01` 同应用启动周期两组各 1，实际收件无重复。 [员工提醒](../testing/employee-reminders/README.md) · [审批提醒](../testing/flow-due-reminders/README.md) | 合同与员工提醒已有桌面收件记录，最新审批提醒及各任务重启后的整合 Safari/正式观察待做。 [合同证据](../testing/contract-reminders/README.md) | 用公司配置确认收件人、时限、重复/丢失处理和任务失效后的行为。 |
| OPS-03／H4-03 | [依赖固定](../testing/dependency-versions/20261201/README.md) 与 [归档核对](../testing/archive-integrity/README.md) 已证，31 个清单、205 份原件有核对。统一版本完整运行与自动化步骤另记。 | 0091 有正式切换和只读复验回执。持续自动验证、同一候选打包后的 Safari 证据和最终交付材料仍待收齐。 [发布记录](../testing/single-site-cleanup/README.md) | 交付负责人确定触发、失败通知、保留原件和验收记录的持续流程。 |
| OPS-04／H4-04 | 0050 / 0085 两个原库分别恢复 106 表 662 行与 144 表 6,800 行。0091→0100 新副本验证原 159 张业务表、670 行逐字段一致。 [两站恢复](../testing/single-site-cleanup/README.md) · [新升级](../testing/server-candidate-check/0091-to-0100/migration-verification.json) | 0091 已在停写后完成真实切站，正式双账号只读有证。0100 尚为副本验证。 | 确认异地备份、保存期限、可接受数据损失和恢复时间，再按发布当日最新备份复验。 |
| UAT-01／H5-01 | [演示工资核对](../testing/payroll-demo-reconciliation/README.md) 和新考勤对账均有合成数据证据。未见同一公司的实际考勤、工资和外部数据逐笔结果。 | 0091 Safari 原账号只读证明入口能用。公司样本的真实业务实操与回读待验。 | 由 HR 和薪资专员提供同一期间脱敏资料，业务负责人确认考勤和工资差异。 |
| UAT-02／H5-01 | 5,000 人花名册导出有证。`0ae7132d` 的 10 万 / 20 万行从提交到回执分别 46.64 / 101.32 秒；同版 5,000 人 × 31 日整月生成 5,000 份工资草稿耗时 240.672 秒。四核对照中 `77e00115` / `e879e116` 的本人申请 3,200 条均成功，HTTP P95 各波次均未达到 500 ms。月考勤另有 200 人实测，仍超目标。 [花名册](../testing/roster-export/README.md) · [大文件](../testing/punch-files/safari-0085/server-scale.json) · [整月算薪](../testing/payroll-scale-5000/server/payroll-scale-dec03-calendar-r1/result.json) · [并发对照](../testing/portal-capacity-latency/README.md) | 0085 Safari 实操 5,001 行，服务器大规模作业有自己的结果。0091 已发布，200 人浏览器、U8 首屏与新版稳定并发尚待验。 | 用可比主机负载重测 200 人排队和页面体验，区分页面首屏、请求 P95、导入及整月算薪。 |
| UAT-03／H5-01 | [员工中心](../../apps/web/src/pages/PortalPage.tsx) 与 HR 入口有分批网页测试，角色入口记录按版本保留。 [角色检查](../testing/permissions/normal-business-role-results.md) | 0091 正式原管理员、原员工登录与只读已证，0079 等独立站有实际表单和审批样例。当前候选的公司电脑端整套实操待验，手机 App/H5 依原决定后续安排。 [正式只读](../testing/single-site-cleanup/README.md) | 让 HR 与员工在电脑端各自完成填报、改错、重提、审批及回查，并记录遇到的阻碍。 |
| UAT-04／H5-01/Gate 4 | [原需求追溯](../requirements/traceability-matrix.md) 和当前清单已有分项回执，完整交付材料及用户结论尚待补齐。 | 0091 统一日常入口有发布事实。`e7d37a9c` 的完整、Safari、正式切换证据分别待齐。 | 按原 AC-01 至 AC-09、范围排除及交付材料逐项提交业务负责人，记录会上结论和签认。 |

## 培训与原遗留

| 原编号／工作包 | 代码与服务器证据 | Safari 和正式发布 | 业务验收与下一步 |
| --- | --- | --- | --- |
| TRAIN-01／培训改进 | [考试规则](../../apps/api/app/services/training_exams.py) 支持及格线、补考、展示权限与原成绩保留。`bc868c30` 两组各 53 项，`d8840dd5` 网页专项 24 项。 [服务器回执](../testing/training-exam-policy/README.md) | 0091 统一站培训专项已有局部证据。管理员与员工从设置到补考和回看的同版 Safari 仍待核。 [统一站专项](../testing/single-site-cleanup/api-check.json) | 结合公司计划核对默认 60 分、通过后结束、补考权限和员工成绩显示。 |
| TRAIN-02／培训改进 | [学习签到和发证](../../apps/api/app/services/training_learning.py) 已接任务、签到、补登和发证。`5c386b4c` 两组各 15 项，`8d5f8b8c` 网页 15 项。课件另有 [上传与权限证据](../testing/training-course-files/README.md)。 [学习证据](../testing/training-learning/README.md) | `388440e7` 独立 Safari 已加课件链接、员工看资料、签到、报学时和考试通过。文件实际上传、补登和自动发证仍需整合 Safari 与正式业务回读。 [课件局部实操](../testing/training-course-files/README.md) | 用公司培训任务核对签到窗口、实际学习时长、复核和证书只发一次。 |
| TRAIN-03／培训改进 | [培训指标](../../apps/api/app/services/training_performance.py) 接完成率、考试通过率和学时。统一站 `28148672` 专项涵盖计分、成绩及 CSV，旧独立回执为两组各 19 项、联合网页 14 项。 [统一站回执](../testing/single-site-cleanup/api-check.json) · [绩效读取说明](../operations/training-learning.md) | 权重、成绩与导入已随 0091 统一交付。绩效负责人、普通员工和只读角色的 Safari 专项未见完成。 | 确认公司培训绩效比例、三项权重及无任务免考核，核对成绩导入后的实际绩效。 |
| EXT-01／原遗留 | [借调和工资分段](../../apps/api/app/services/secondment_payroll.py) 已接跨月分段和合并一张工资条，`8fd39bbe` 两组各 23 项。借调员工可按指定日期从管理员提供的备选班次中申请。批准前保留原班，若审批前选项已被撤下，原单暂停办理。[员工调班入口](../../apps/api/app/api/schedule_change_requests.py) · [备选班次核对用例](../../apps/api/tests/test_secondments.py)。 [借调证据](../testing/secondments/README.md) · [员工调班实操](../testing/schedule-change-approval/README.md) | 0084 做过员工和主管调班 Safari，借调两部门与合并发放的同版整链 Safari，以及其正式角色复核待补。 | 已确认非借调员工由考勤管理员提出调班。核对借入、借出部门各自只见对应日期及金额，全公司合并无重复。 |

## 恢复工作后的服务器复验

- 海外不定时班按实际先后配对。秋季两次凌晨 1:30 相隔一小时，扣除固定休息后再合计出勤。首次测试使用了错误的班次编号，第一组 62 项通过、1 项在创建班次时被拒绝。改为与网页一致的编号后，两组各 63 项通过。[复验回执](../testing/group-timezones/irregular-7c06a0a1.json)
- 海外弹性班 10:30 到岗、最晚允许 10:00 到岗时，迟到 30 分钟。19:30 下班且扣除原午休后，计 8 小时出勤。两组各 63 项通过。[弹性班回执](../testing/group-timezones/flexible-7ac91d23.json)
- 大文件现按文件涉及的员工和排班日查时区。大文件、小文件、设备报送和对账两组各 26 项通过。十万及二十万行新路径的耗时、内存另行核对。[导入回执](../testing/group-timezones/file-effective-days-d52e5f53.json)
- 人员附件、银行代发、时区设置的岗位检查两组各 25 项通过。[岗位检查回执](../testing/permissions/attachment-bank-timezone-0d9668a5.json)
- 旧整套测试出现一次登录检查失败，单独重跑原文件得到 26 项通过、1 项失败。测试客户端复用了已关闭运行环境的数据库连接。修正测试客户端的连接释放后，原文件两组各 27 项通过，两处原连接异常均未再出现。旧版整套测试与修复版整套测试的结果另行登记。[登录复验回执](../testing/server-candidate-check/login-lifecycle-d11e5666.json)
- 按人锁定考勤时，缺了哪段出勤依据，要对照员工当地班表、打卡和已经批准的请假逐段核对。服务器验证了当地 00:00 到 08:00 完整上班的两个例子。排班都是 480 分钟，实际出勤分别是 420 和 540 分钟，锁定后均为零旷工。另一个例子只有下班卡，也没有请假或其他出勤依据，锁定预览列出当地整班 480 分钟待核定。含原有锁定流程，两种设置各通过 30 项。[锁定检查回执](../testing/group-timezones/local-schedule-lock-7f3f70ea.json)
- 人员附件、银行代发和时区设置的网页权限检查通过 37 项。[网页检查回执](../testing/permissions/attachment-bank-timezone-web-0d9668a5.json)
- 已批准的跨夜请假按当地班表扣除请假时段，实际出勤按剩余时段内有效打卡计算。首次 79 项中 10 项在提交演示假别时被拒绝，检查发现假别编号含页面不允许的连字符。改用有效编号后，同组全部用例在两种设置下各通过 79 项。[请假及班次回执](../testing/group-timezones/approved-leave-1ac658c6.json)
- 旧打卡的新增时区栏全部为空时，升级前保存的核对依据继续有效。有新的时间信息时，系统会重新核对。连同考勤锁定流程，两组各通过 31 项。[旧打卡核对回执](../testing/group-timezones/legacy-punch-lock-b37cec76.json)
- 员工按当地班表 00:00 至 08:00 上班，其中 00:00 至 04:00 已批准请假，仅剩一张 08:00 的下班卡。锁定预览列出 240 分钟请假和 240 分钟待核定缺卡。准备测试时更改岗位后，旧登录已失效；用重新登录的同一测试用户复验，两组各 32 项通过。[半班请假与缺卡](../testing/group-timezones/local-leave-lock-b4ae82dc.json)
- 员工补卡同时保留实际打卡日和排班日。遇到当地同一钟点出现两次，可明确选择哪一次。批准、生效、重算和旧资料在两种设置下各通过 132 项。[补卡检查回执](../testing/group-timezones/makeup-time-26c6293e.json)
- 补卡申请被退回后，员工可以修改实际时刻，也能把两张卡改成一张。服务器网页 8 项通过，包括清除原来选的重复钟点、保留原申请编号。首轮测试返回的演示资料格式不符，第二轮读取了隐藏的下拉选项，改为检查员工可操作的选择框后通过。[网页回执](../testing/group-timezones/makeup-resubmit-web-462ea2ba.json)
- 同一当地日只按实际打卡算加班时，工作日示例 140 分钟按生效规则计 90 分钟，工资采用该日的 2.5 倍设置。休息日重复钟点实际相隔 60 分钟，按演示规则转 90 分钟调休，重算后余额只增加一次。首次准备演示加班规则时误把调休假别编号写进规则主表，修正为系统在核对规则时选择唯一调休假别，两组各通过 58 项。[加班和调休回执](../testing/group-timezones/punch-overtime-453ec58a.json)
- 固定月薪出勤比例和小时工资的服务器基线，两种设置各通过 56 项。当天按当地排班完整上完，固定月薪计满一天；真实应上 7 小时、实际出勤 3.5 小时，固定月薪计半天。小时工资仍采用实际工时。基线另保留调薪前后缺勤均按平均月薪计算的两个对照结果，反映修改前行为。后续调薪须按缺勤发生日分段计薪，单独验证。[逐日工资基线](../testing/group-timezones/fixed-salary-baseline-a055a582.json)
- 海外加班按已批准时段、审批与打卡交集、两者取较短三种方式，含跨夜归属和夏令时重复钟点。首次三项审批资料缺失时均正确拒绝重算，检查错误地仅寻找“待核对”字样。改为核对具体缺少审批来源的提示并检查原日报后，两组各 166 项通过。[审批加班复验](../testing/group-timezones/approved-overtime-a27f03c7.json)
- 员工中心多人访问测量先用两名演示员工核对。两版各自登录后，8 次申请和考勤读取均成功并逐条对上。同一员工的两版内容一致，隔离库业务记录前后相同，临时资源已清理。200 人耗时另行核对。[两人检查回执](../testing/portal-capacity-latency/a055a582-two-employee-pilot-r1.json)
- 海外员工按当地归属日核对每周、每月和考勤周期的加班上限。有效申请和实际打卡能对应到具体时段时合并，重叠时间只计一次。只有合计时长、无法定位重复时段的记录会提示考勤管理员核对。两组各 177 项通过。[海外加班上限回执](../testing/group-timezones/overtime-limits-613929eb.json)
- 工资明细已准备显示调薪和缺勤的计算说明。对按出勤折算的固定工资，首末月提示使用当天的月薪除以 21.75，再乘以缺勤天数。旧工资条沿用原说明，未获工资金额权限的账号看不到这项说明。服务器网页 23 项通过；具体工资金额、同版完整测试和 Safari 操作另行核对。[薪资网页检查回执](../testing/group-timezones/first-last-pay-web-a1de828a.json)
- 旧版 35fb7e9d 的整套检查已退出。后台第一组 4,319 项通过，1 项登录测试失败，0 项准备错误；第二组和整套网页测试未执行。1,077 份来源核对一致，测试容器和网络已清理。修复后的登录文件两组各 27 项通过，仍须在最终工资版本重新跑整套。[旧版完整检查结果](../testing/server-candidate-check/full-result-35fb7e9d.json) · [登录修复专项](../testing/server-candidate-check/login-lifecycle-d11e5666.json)
- 200 人在服务器隔离环境复验本人申请分页。两版共 8,000 次读取返回成功，一次对照请求的代理上游先返回 502、后返回 200，因此有 7,999 份完整分段计时。候选 20 人时 P95 为 592.005 毫秒，200 人时为 1,777.811 毫秒，均超过 500 毫秒目标。200 人候选最慢 40 条请求中，约 1.73 秒在应用现有计时之外，尚待定位。Astra 已独立核对现有计时起止位置。隔离资料未发生变化，临时环境已清理。月考勤仍只有两人先导记录。[四核实测及区间对照](../testing/portal-capacity-latency/a055a582-matrix-r1.md)
- 用两名演示员工验证新的分段计时。五轮 10 次本人申请读取均成功，返回资料与四层请求编号逐条核对一致。三处各约 50 毫秒的测试延时均落在预定区段，关闭延时后再验通过。首轮一项因验证容差过窄退出，原回执保留，重验只调整容差。新计时工具在 20 人、200 人下的实测待做。[计时方法与两轮回执](../testing/portal-capacity-latency/probe/asgi-latency.md)
- 12 月 10 日收齐暂停前两轮工资验证。原版第一种设置 139 项通过、5 项未通过。三项在已离职员工登记时区时结束，另外两项确认原按四位出勤系数算出的计税收入 21,047.48 元被改成了 21,048.39 元。只调整离职样例的准备顺序后，三份测试在两种设置下各 73 项通过。原失败记录保留。单一标准整期工资保留原公式取整的后续复验另记。[首轮结果](../testing/group-timezones/daily-wage-failures-03e937fe.json) · [离职复验](../testing/group-timezones/employment-date-wage-retrial-084f3589.json)
- 12 月 10 日，`f8df2d48` 在服务器两种设置各通过 202 项。工资专项覆盖首末月、调薪、跨月尾款、整期单一标准的旧取整、年度待扣、真实薪资角色查阅与锁定。正常岗位确认首末月 3,816.09 元、延续计薪缺半天后 7,816.09 元。旧用例计税收入 21,047.48 元恢复原结果。已合入已锁工资保持与旧草稿提示重算的验证。1,120 份源码前后核对一致，隔离资源已清理。[两组服务器回执](../testing/group-timezones/dated-attendance-annual-carry-f8df2d48.json)
- Astra 就 `f8df2d48` 独立核对了工资金额、薪资角色范围和锁定数据。专项内未发现已证实的发布阻断问题。三组年度样例核对了全勤、旷工和调薪加旷工，现有样例仅有旷工时，两种还原金额相同。另补同月有旷工与其他出勤扣减、三种金额均不同的用例。整套、Safari 和正式发布继续分别留证。
- 12 月 10 日完成 20 人、200 人四层计时复验。3,200 次本人申请分页均成功，候选 P95 分别为 595.883 毫秒和 1,667.282 毫秒，性能目标仍未达到。200 人档最慢 40 条的同请求数据表明，主要时间落在当前应用测量边界之外，仍需核对进入应用前、传输和代理读取。正式容器未切换，测试清理通过。 [并发及分段回执](../testing/portal-capacity-latency/asgi-matrix-20261210/README.md)
- 同月既有旷工又有早退的年度待扣样例已在 `fba37dfe` 两种设置各 18 项的专项中通过。真实薪资专员试算并锁定，三种核算金额分别为实际应发 446 元、只还原旷工 462 元、还原全部考勤扣减 466 元。实际扣回 446 元、待扣 754 元，原单与重复锁定保护一并核对。该提交只新增测试，应用代码沿用 `f8df2d48`。同一提交的完整服务器验证已启动，验收待其终态。 [新版年度追加回执](../testing/group-timezones/distinct-annual-attendance-fba37dfe.json)
