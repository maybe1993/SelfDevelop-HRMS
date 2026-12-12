# AC-04 薪资黄金用例对照

## 12 月 12 日补充核对

- PAY-G10、G18、G19 的[重开和逐笔核对](../permissions/payroll-relock-and-scope-20261212.md)已有后续版本的验证。原工资及其累计税款历史保留，重新锁定时按最新版重算本期税款。薪资专员逐笔确认的补扣款直接影响实发，不能再重复计税。重试同一次锁定时只更新一次。
- 病假由 240 分钟改为 120 分钟的演示中，工资重新核定后、带入原调整前的实发为 92,482.25 元。原来只补发 15 元时，选择沿用得到 92,497.25 元，选择已计入新版仍为 92,482.25 元。
- 下面各版的原记录保留。下文提到的重开尚未实现，指当时的旧版本。整套网页验收、真实工资对账和付款另行确认。

### 同一份工资方案的实际计算检查

`23642aa4` 两组各 17 项。三个演示场景均已独立核对，详见[分版金额与原记录](../permissions/payroll-relock-and-scope-20261212.md)。

| 对应原编号 | 这次核对的结果 | 还要留意 |
| --- | --- | --- |
| PAY-G01、G14 | 满勤员工两月各应发 29,000 元。11 月扣税 702 元，12 月扣税 1,458 元，累计 2,160 元。12 月试算没有提前变动个税记录。 | 岗位工资与餐补使用演示方案固定金额。实际按人取数另核。 |
| PAY-G04、G21 | 同方案下年薪 24 万和 36 万的两人各算 12 期。月发 10,000 元和 22,500 元，12 月另发 12 万和 9 万。全年各发足对应年薪，年末重新锁定没有重复计入。 | 两人的个人缴费都按演示条件每月 600 元计。 |
| PAY-G10、G18、G19 | 单笔补发、单笔扣回和两笔同时存在的 8 种处理已核对。原记录保留。 | 只计算薪资专员逐笔确认要沿用的补扣款。付款情况由公司核对。 |

### 迟到、计件、加班和个税

| 原编号 | 服务器核对的结果 |
| --- | --- |
| PAY-G03 | 一个月迟到 5、8、11 分钟。宽限从 5 分钟改为 8 分钟后，异常从 2 次变为 1 次，实际迟到合计仍为 24 分钟。演示工资方案另有计算规则，均采用 9 分钟，应发 99,910 元。公司实际算法待业务验收。 |
| PAY-G06、G07 | 工作日加班 150 元、休息日加班 100 元、法定节假日加班 150 元，合计加班费 400 元，实发 8,395 元。 |
| PAY-G08 | 同一计件项目 11 月和 12 月分别取 12 元和 16 元。另一份跨月登记按实际生产月份取价。这一项核对的是计件资料。 |
| PAY-G09 | 计时 5,880 元、计件 4,400 元，旷工扣一次 280 元，个人缴费 600 元，个税 132 元，实发 9,268 元。 |
| PAY-G11 至 G13 | 两个月分别按缴费上限和下限计算。第二个月累计个税 20,508 元，减上月已扣 6,800 元，本月扣 13,708 元。 |
| PAY-G22 | 月薪 21,750 元，10 月 26 日到 11 月 25 日有 22 个工作班、两天各 1 小时加班。固定 21.75 天时加班费 375 元，按 22 班折算时为 370.74 元。只锁定按排班计算的工资，固定天数方案保留为草稿。 |

G06 至 G09、G11 至 G13 在 `22d19f1c` 核对，G03、G22 在 `a0dbcda3` 核对。[首轮未通过的原因和分版结果](../permissions/payroll-relock-and-scope-20261212.md)单独记录。以下保留原核对清单。

### 两天旷工、缴费资料和重复试算

`995a4181` 的 5 份服务器检查在两种设置下各 18 项通过，已逐项独立复核。

| 场景 | 实际结果 |
| --- | --- |
| PAY-G02 两天旷工 | 两个工作日分别核定 480 分钟。月薪 21,750 元，按 21.75 天、每天 8 小时折算，扣 2,000 元。计税收入 19,750 元，个人缴费 600 元、个税 424.50 元，实发 18,725.50 元。上月已锁工资、原考勤和核定记录保持。 |
| PAY-G15 两类缴费都缺少资料 | 社保和公积金均无当月参保依据时，先提示社保缺资料。独立登录仍可查到原草稿社保 500 元和公积金 100 元。参保记录保留，未写入个税。仅验证了原参保区间已结束的情况。 |
| PAY-G16 重复试算 | 同一普通角色先后重试，再从两个登录同时重试。重新登录仍只有一份任务、一份明细和原来的两项工资项目，实发 92,480 元，个税尚未登记。 |
| PAY-G17 重复锁定 | 两个管理员登录同时办理，第二次采用已有结果。原收入、扣除和个税只累计一次，原锁定人和时间保留。另有写入途中失败后重试的检查。 |

### PAY-G20 同一个方案换版

`f3458c41` 两种服务器设置各 42 项，网页 67 项。原工资按第一版月薪计算。发布同编码的第二版后，旧工资重开时仍按第一版的公式。更正月薪后，11 月应发从 100,000 元变为 110,000 元，实发差额 9,000 元，原记录保留。12 月选择第二版，按月薪另加 2,000 元，试算应发 112,000 元。12 月未锁定，未验证原方案本身损坏的情况。详见[分版结果](../permissions/payroll-relock-and-scope-20261212.md)。

## 优先补验的三个案例

1. **PAY-G03 月薪迟到 3 次。** 同一固定月薪员工一月三次迟到，分别取低于、等于和超过已确认的阈值。三次迟到的合成试算已补，个人宽限变化后原扣减分钟和试算金额保持。公司实际扣减公式及锁定回读待用公司样本核对。
2. **PAY-G10 病假。** 已确认按发生当天的参保地取规则，由薪资专员核定工龄和病假工资基数。按 HR 维护的生效规则核对已批准病假及工资结果，资料不齐时提示补齐再锁定。实际比例由公司维护。
3. **PAY-G18 重开及反冲。** 只重开下月工资尚未开始试算的员工。以一批中部分员工符合条件的案例核对原记录、个税和计件，重算后由薪资专员另行核对付款，保留原工资条和原付款记录。

原预期来自[工资引擎 §10](../../design/payroll-engine.md#10-黄金用例回归测试基线)。`2032d8e1` 的两个服务器设置各 105 项，主回执只列 8 份测试文件。表内“有，部分”表示所链文件纳入该专项，实际断言只覆盖原案例的一部分。“无”表示该专项未列出对应文件，或未找到对应的可执行断言。旧证据按各自版本记录，原 AC-04 仍待逐项验收。[本版专项及独立回读回执](../server-candidate-check/payroll-day-count-api-2032d8e1.json)

## 原期待与当前断言

| 原编号与预期 | 当前最贴近的断言 | `2032d8e1` 专项 | 旧证据与验收缺口 |
| --- | --- | --- | --- |
| PAY-G01 月薪满勤。应发 = 基本+岗位+餐补；个税 = 累计预扣算得值。 | `test_actual_payroll_calculation_uses_tax_engine_without_writing_ledger` 核对 10 万收入的应扣税 6,920、实发 92,480，试算时税台账为空。[断言](../../../apps/api/tests/test_payroll_tax_pipeline.py#L13-L27) | 无。 | [8874a85 专项](../field-visibility/payroll-api-r1/api-verification.json)列该文件。待以同一满勤员工的基本、岗位和餐补逐项求和，并对上累计预扣。 |
| PAY-G02 月薪缺勤 2 天。缺勤扣减 = 基本/21.75/8×16 小时（用可配置的月工作日，默认 21.75）。 | `TestAbsentDeduction::test_two_day_absence_deducts_two_days` 断言 21,750 元缺 2 天扣 2,000 元。当前计薪相邻项 `test_first_or_last_month_uses_employed_calendar_gross_then_21_75_absence` 断言首末月应发 3,816.09 元。[两天扣减](../../../apps/api/tests/test_payroll_basis.py#L90-L95) · [首末月](../../../apps/api/tests/test_salary_proration_on_date.py#L75-L83) | 有，部分。首末月文件在名单，两天扣减文件未列。 | [f8df2d48](../group-timezones/dated-attendance-annual-carry-f8df2d48.json)列首末月及真实缺勤文件。待同一工资方案核对足额 16 小时、扣减和锁定回读。 |
| PAY-G03 月薪迟到 3 次。按规则扣减，迟到阈值可配置。 | `test_personal_tolerance_does_not_change_actual_payroll_or_tax` 用实际迟到 8 分钟的一天，变更个人宽限后异常标记取消，样例公式取到的 3 分钟及工资、税费保持。[断言](../../../apps/api/tests/test_punch_tolerance_payroll_amount.py#L95-L128) | 无。 | [d83d357d 宽限专项](../server-candidate-check/employee-punch-tolerance-api-20261211.json)记录金额。同镜像另行完成 [三次迟到合成补验](pay-g03-and-punch-tolerance-2032d8e1.json)。实际迟到共 24 分钟，试算公式采用 9 分钟，个人宽限变化后两次试算均应发 99,910 元。公司实际扣减公式与锁定回读仍待业务核对。 |
| PAY-G04 逐人年薪分摊。每人按其档案年薪×发放比例/12；年底发剩余部分；两人年薪不同则结果不同。 | `TestBuildFields::test_annual_50_percent_monthly` 断言年薪 24 万、50% 月摊为 10,000 元。`test_non_payment_month_advances_then_payment_month_reclaims_once` 核对另一规则下年末发放 20,000 元且代垫只收回一次。[月摊](../../../apps/api/tests/test_payroll_inputs.py#L138-L154) · [年末](../../../apps/api/tests/test_annual_payroll_api.py#L93-L120) | 无。 | [f8df2d48](../group-timezones/dated-attendance-annual-carry-f8df2d48.json)列年末测试所在文件。待同方案两人、逐月实发与年底余额累计对账。 |
| PAY-G05 计时 + 工作日加班。时薪 = (基本+岗位)/21.75/8；加班 ×1.5。 | `TestHourlyRate::test_hourly_rate_uses_21_75_and_8_hours` 和 `TestOvertimePay::test_workday_overtime_1_5` 分别断言 125 元时薪、8 小时加班 1,500 元。`test_specialist_adopts_multiplier_only_on_its_effective_day_and_keeps_locked_amount` 实测默认 1.5 与生效日改用 2.5 合计 475 元。[默认算式](../../../apps/api/tests/test_payroll_basis.py#L60-L72) · [工资实算](../../../apps/api/tests/test_payroll_overtime_compensation.py#L139-L158) | 有，部分。加班实算文件在名单。 | [f8df2d48](../group-timezones/dated-attendance-annual-carry-f8df2d48.json)也列加班实算文件。待把基本与岗位的合计基数、时薪、默认倍率和锁定金额放在同一明细核对。 |
| PAY-G06 休息日加班 ×2。 | `TestOvertimePay::test_restday_overtime_2` 断言 125 元 ×8 小时 ×2 = 2,000 元。`test_paid_rest_and_holiday_minutes_use_their_own_rates` 实算休息日自定义 2.5，含其他加班合计 450 元。[默认倍率](../../../apps/api/tests/test_payroll_basis.py#L74-L75) · [自定义实算](../../../apps/api/tests/test_payroll_overtime_compensation.py#L333-L351) | 有，部分。名单内实际用例使用 2.5。 | [f8df2d48](../group-timezones/dated-attendance-annual-carry-f8df2d48.json)列实算文件。默认 ×2 的工资链路待同版核验。 |
| PAY-G07 法定节假日加班 ×3。 | `TestOvertimePay::test_holiday_overtime_3` 断言 125 元 ×8 小时 ×3 = 3,000 元。`test_paid_rest_and_holiday_minutes_use_their_own_rates` 实算节假日自定义 3.5。[默认倍率](../../../apps/api/tests/test_payroll_basis.py#L77-L78) · [自定义实算](../../../apps/api/tests/test_payroll_overtime_compensation.py#L333-L351) | 有，部分。名单内实际用例使用 3.5。 | [f8df2d48](../group-timezones/dated-attendance-annual-carry-f8df2d48.json)列实算文件。默认 ×3 的工资链路待同版核验。 |
| PAY-G08 计件采用该月生效单价，不用当前单价。 | `test_price_priority_and_cross_month_versions` 对比 11、12 月的来源、有效月、单价和金额。`test_cross_calendar_pay_period_quotes_actual_production_month` 核对同笔 12 月批次取两个月历史价，合计 23 元。[同月对照](../../../apps/api/tests/test_piecework_prices.py#L58-L78) · [跨月对照](../../../apps/api/tests/test_piecework_prices.py#L98-L116) | 无。 | [历史单价专项](../piecework-prices/verification.json)保留两个具名用例在原版的通过结果。当前候选的同版回执待补。 |
| PAY-G09 计件+计时混合。两部分独立求和后再扣缺勤。 | `test_demo_wages_from_punches_and_reviewed_output` 的混合样例分开核对计时 5,740 元、计件 4,400 元，应发 10,140 元，锁定税 136.20 元。[断言](../../../apps/api/tests/test_demo_payroll_reconciliation.py#L55-L102) | 无。 | [bf68d1ab 演示专项](server-bf68d1ab.json)有两部分、锁定及发放回执。计时直接采用实际分钟，尚需核对“独立求和后再扣缺勤”及是否只扣一次。 |
| PAY-G10 病假，工龄 3 年、参保地 A 命中相应支付比例。 | `test_ineligible_or_unknown_profile_cannot_use_personal_or_hr_entry` 只证明 `sick` 在该场景的假别清单中。两种服务器设置各通过 4 项病假配置检查，涵盖地区、工龄档、时长档和规则版本。[假别断言](../../../apps/api/tests/test_leave_employee_eligibility.py#L45-L56) | 无。 | [工资规则配置专项](payroll-sick-config-c7d20bec.json)使用合成地区和比例。[参保地与工资差额专项](payroll-sick-and-reopen-45e2ea72.json)验证按发生日选择地区、半天病假和只补扣差额。[设置权限专项](payroll-sick-management-12f89b4a.json)验证普通角色维护地区规则和员工核定。[已批准病假取数和结账复验](payroll-sick-attendance-and-revision-bd8fc023.json)核对排班、休息、跨夜、海外及锁定回读。[工资依据核对](payroll-sick-source-basis-42014a8e.json)核对分日来源变化和差额。[正常工资试算及锁定](payroll-sick-trial-and-lock-8c4a890d.json)两种服务器设置各通过 16 项，网页 8 项通过。核对补扣、角色、同段重复和锁定后回查。[已锁病假资料复验](payroll-sick-locked-sources-dc96317e.json)两种服务器设置各 21 项通过，包含缺损资料、部分重叠及并发。[普通部门角色](payroll-sick-ordinary-roles-1c18aa67.json)两种设置各 2 项通过。[新版锁定、零差额及角色整合专项](payroll-sick-final-lock-ccb328a1.json)两种设置各 24 项通过。 |
| PAY-G11 社保基数超上限，按上限算。 | `TestClampIntegration::test_base_clamped_to_ceiling` 断言申报 50,000、采用 30,000，个人养老 2,400 元。[断言](../../../apps/api/tests/test_insurance_service.py#L159-L167) | 无。 | [8874a85 专项](../field-visibility/payroll-api-r1/api-verification.json)列该文件。待同版按公司生效政策核对工资引用。 |
| PAY-G12 社保基数低于下限，按下限算。 | `TestClampIntegration::test_base_clamped_to_floor` 断言申报 2,000 时按 4,000×8% 算个人养老 320 元。[断言](../../../apps/api/tests/test_insurance_service.py#L169-L175) | 无。 | [8874a85 专项](../field-visibility/payroll-api-r1/api-verification.json)列该文件。待同版确认基数及各受影响分项和工资明细。 |
| PAY-G13 个税专项附加扣除后累计应纳税额正确。 | `test_new_tax_input_refuses_old_draft_then_retrial_keeps_history` 核对新扣除使原试算无法锁定，重算税 6,820 元，旧扣除输入保持。[断言](../../../apps/api/tests/test_payroll_tax_pipeline.py#L31-L45) | 无。 | [8874a85 专项](../field-visibility/payroll-api-r1/api-verification.json)列该文件。待同版逐项核对累计应纳税额、已缴税及本月差额。 |
| PAY-G14 累计预扣跨月。2 月起累计已预扣正确，不重复累加。 | `TestCumulativeMethod::test_two_months_accumulate` 断言 1 月扣 150，2 月累计应税 10,000、本月扣 150、累计已缴 300 元。[断言](../../../apps/api/tests/test_payroll_tax.py#L193-L207) | 无。 | 当前有计算断言。待以同一员工 1、2 月实际锁定及重复操作核对税台账，收齐本版回执。 |
| PAY-G15 无社保规则，报错阻断，金额不静默按 0。 | `test_missing_other_component_never_counts_as_stopped` 断言只登记一项停缴且另一项缺依据时被拒，工资原记录保留。为另一项明确登记停缴后才可按零锁定。[断言](../../../apps/api/tests/test_insurance_payroll_months.py#L162-L179) | 无。 | [f681df6 专项](../insurance-monthly-payroll/wages-server-2.json)列该文件。两项均缺规则及原案阻断的同版证据待补。 |
| PAY-G16 幂等重算。相同幂等键不产生第二张工资单。 | `test_shifted_windows_keep_two_pay_months_and_settle_departure_once` 两期分别重复试算，按原任务读取的金额、时段和依据一致，锁定后旧期仍保持。[断言](../../../apps/api/tests/test_payroll_attendance_period_flow.py#L157-L199) | 有，部分。 | 现有断言回读原任务。待在同键顺序和并发重试中逐次核对返回任务和明细 ID，并查库确认行数为一。 |
| PAY-G17 重复锁定，台账不二次累加。 | `test_same_task_parallel_lock_accumulates_once` 断言一笔并发请求重复，累计收入、扣除和税只记一次。专项内的 `test_real_specialist_uses_daily_dst_fraction_without_changing_old_locked_payroll` 对照重复锁定前后快照一致。[并发台账](../../../apps/api/tests/test_payroll_transactions.py#L141-L153) · [本版锁定回读](../../../apps/api/tests/test_payroll_dst_real_role.py#L208-L212) | 有，部分。重复锁定与快照覆盖，专门的并发台账文件未列。 | [684ce64 并发回执](../settings-reference-scope/r5/payroll-concurrency-verification.json)有各设置 7 项及只累计一次的证据。本版并发与台账版本对照待补。 |
| PAY-G18 重开后重算，台账已反冲，税额正确。 | `test_failure_after_tax_write_rolls_back_entire_lock_then_retry` 断言锁定途中失败会撤销税写入，重试后按预期累加。[事务断言](../../../apps/api/tests/test_payroll_transactions.py#L190-L212) | 无。 | [684ce64](../settings-reference-scope/r5/payroll-concurrency-verification.json)覆盖锁定事务失败和重试。当前试算入口拒绝覆盖已锁任务，并引导使用调整单。[按人工资月试算记录](payroll-month-start-5e94ff27.json)两种设置各 18 项通过。[按人重开资格专项](payroll-sick-and-reopen-45e2ea72.json)覆盖本期发条、已生成代发文件、调整记录和次月试算。[按人修订档案](payroll-sick-attendance-and-revision-bd8fc023.json)核对并发只保存一档、已确认工资条及原调整和代发资料保持。[个税预核对专项](payroll-reopen-tax-readiness-dd82b4b5.json)两种服务器设置各通过 14 项，覆盖末期可直接重建的条件、后续已锁月份需按月重放、资料不全转人工核对。原工资和个税台账保持。[原工资复算个税累计](payroll-reopen-tax-rebuild-3fc96e9f.json)与[缺损字段复验](payroll-reopen-tax-rebuild-bd207626.json)各自两种设置每组 38 项通过。[按人登记、取消和次月试算](payroll-reopen-registration-e1ed6820.json)两种服务器设置各通过 40 项，补算问题已另列修复。重算、冲回台账及重新锁定仍待实现和测试。[当前试算保护](../../../apps/api/app/api/payroll.py#L847-L852) |
| PAY-G19 锁定后补发生成调整单，原单不被覆盖，税务影响正确。 | `test_two_adjustments_based_on_same_read_apply_once` 断言补发只追加一次、原金额和台账保持。`test_adjustments_are_separate_original_records_and_do_not_reduce_gross_annual_sources` 核对调整保留为独立来源。[调整与税台账](../../../apps/api/tests/test_payroll_adjustment_form.py#L12-L33) · [本版原件回读](../../../apps/api/tests/test_annual_opening_native_sources.py#L97-L115) | 有，部分。名单内覆盖独立来源及原记录，补发并发文件未列。 | [bf68d1ab 演示专项](server-bf68d1ab.json)的两笔仅调整实发，旧税保持。原设计要求涉及计税变化的补发如何记入税台账，仍须按公司规则另验。 |
| PAY-G20 规则版本变更后重算历史，使用历史规则快照，结果可解释。 | `test_original_formula_is_read_without_current_scheme_items_or_profile_inference` 修改当前公式后读取的原工资来源保持。`test_specialist_adopts_multiplier_only_on_its_effective_day_and_keeps_locked_amount` 核对版本、生效日和旧锁定额。[历史读取](../../../apps/api/tests/test_annual_opening_native_sources.py#L225-L236) · [生效日与锁定](../../../apps/api/tests/test_payroll_overtime_compensation.py#L150-L184) | 有，部分。已覆盖历史读回和锁定保护。 | 待用一份经确认允许重算的历史样本，主动更换规则后执行历史试算，对照采用的旧规则版本、金额和解释。 |
| PAY-G21 A 年薪 24 万、B 年薪 36 万，同方案下月发金额分别正确。 | `TestBuildFields::test_annual_converted_to_monthly` 断言 24 万对应月薪 20,000。`TestBuildFields::test_different_annual_different_pay` 用 24 万和 36 万断言两者结果不同。[断言](../../../apps/api/tests/test_payroll_inputs.py#L131-L154) | 无。 | 需在同一方案中核对两人的精确月发金额、各自发放比例及锁定结果。 |
| PAY-G22 折算月工作日可配置。改为 22 天后，全系统日薪/时薪重算结果随之变化且历史快照不变。 | `test_pay_definition_uses_employee_attendance_window` 核对四种来源、十天工资与生效范围，日历变化拒绝过期试算锁定。`test_shifted_windows_keep_two_pay_months_and_settle_departure_once` 核对固定尾款 3,200 元、加班随方案变化以及旧期锁定金额保持。[四种方式](../../../apps/api/tests/test_payroll_day_count_methods.py#L25-L31) · [失效与读回](../../../apps/api/tests/test_payroll_day_count_methods.py#L92-L125) · [尾款与旧期](../../../apps/api/tests/test_payroll_attendance_period_flow.py#L157-L199) | 有，按现行规则覆盖所列样本。原全局 22 天断言未见回执。 | 实际按下节现行口径验收。待同版补齐四种方式对日薪、时薪、加班和首末月缺勤的逐项对照，并核对另一方案和已锁工资。 |

## 同版工资锁定和个税补验

服务器两种设置各通过 12 项，Astra 已逐项核对范围。G17 的并发重复锁定只累计一次，随后重试仍保留原锁定记录。G19 的补发竞争只写入一次，原金额与个税保持，另行冲回后员工可在工资条核到两条调整。G15 缺一项社保或公积金依据时拒绝锁定；两月个税累计、两天缺勤折算及不同年薪结果各有计算断言。G18 另外核对了锁定提交前失败的四种情况及重试。已成功锁定后重开及冲回仍待实现和验证。 [服务器补验](payroll-golden-tax-lock-2032d8e1.json)

## 新确认的两项工资规则

- **PAY-G10 病假工资。** 审批通过后已有原假别、实际时段和审批编号，排班规则也能算出应采用的净请假时间。已增加病假基数、工龄及地区比例的版本记录，规则配置通过隔离检查。工资草稿已能按日核对这段病假原已计入的金额，试算只补扣差额。已锁工资保留采用的依据。已确认按员工发生病假当天的参保地匹配规则，由薪资专员核定工龄和基数。支付比例须由 HR 按地区、工龄和生效日期维护，实际比例和有效范围由公司办理时提供。 [原请假记录](../../../apps/api/app/services/approval_completion.py) · [工资采用的考勤资料](../../../apps/api/app/services/payroll_inputs.py) · [待确认事项](../../requirements/open-questions.md)
- **PAY-G18 已锁工资更正。** 当前已有按调整单更正并保留原工资和个税的做法。已确认保留重开例外，只能重开下月工资尚未开始试算的员工。原工资条和付款记录继续保留，重算后由薪资专员另行核对付款。个税预核对已在服务器专项验证，真实员工锁等待由独立连接确认，Astra 已独立复核。后续仍需验证实际重开、个税反冲、重算和重新锁定。此前锁定失败后的事务回滚记录继续保留。 [个税预核对专项](payroll-reopen-tax-readiness-dd82b4b5.json) · [后续业务决定](../../design/attendance-payroll-decisions-2026-11-28.md) · [当前试算保护](../../../apps/api/app/api/payroll.py#L847-L852)

## PAY-G22 的现行验收口径

原文保留“改为 22 天后，全系统日薪/时薪重算结果随之变化且历史快照不变”。已确认的规则按**薪资方案**选固定 21.75 天、自然日、工作日或排班日。旧方案沿用固定 21.75 天，后三种用本人工资采用的考勤起止日期确定天数。方案的天数用于日薪、时薪、加班以及首末月缺勤。**跨月离职的固定工资尾款统一按 21.75 天折算，加班单算。** 试算后依据变化需重新试算，已锁工资原样留存。[现行工资口径](../../design/payroll-attendance-months.md)

原全局改值的断言与当前按方案取数、固定尾款例外存在口径差异。可用公司认可的考勤周期，让某一非固定方案实际得到 22 天，核对该方案的工资计算和历史保护，并独立读取其他方案与固定尾款。此索引保留历史条目和当前证据，验收意见待业务负责人记录。
