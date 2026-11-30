-- 只读检查：旧程序不认识新的个税或公出出勤依据，已有新记录时暂停自动回退。
DO $$
BEGIN
  -- 显示规则为空也表示“全部隐藏”，不能据此允许旧程序忽略这些设置。
  -- 该自动回退路径没有目标程序能力证明，因此新目录建立后必须人工核对兼容版本。
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema='public' AND table_name='role' AND column_name='field_visibility') THEN
    RAISE EXCEPTION '已建立角色内容显示设置，旧程序可能重新显示已隐藏内容；请核对兼容版本，自动回退已暂停';
  END IF;
  IF to_regclass('public.payroll_piecework_sheet') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM payroll_piecework_sheet)
       OR EXISTS (SELECT 1 FROM payroll_piecework_version)
       OR EXISTS (SELECT 1 FROM payroll_piecework_review) THEN
      RAISE EXCEPTION '已有计件提交或审核资料，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='payroll_detail' AND column_name='piecework_payroll_basis') THEN
    IF EXISTS (SELECT 1 FROM payroll_detail WHERE piecework_payroll_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有工资采用的计件依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='attendance_lock_event' AND column_name='closing_basis') THEN
    IF EXISTS (SELECT 1 FROM attendance_lock_event WHERE closing_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有缺卡核定历史（包括已解锁记录），请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='daily_attendance' AND column_name='closing_result') THEN
    IF EXISTS (SELECT 1 FROM daily_attendance WHERE closing_result IS NOT NULL OR closing_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有缺卡核定日报或依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='payroll_detail' AND column_name='absence_payroll_basis') THEN
    IF EXISTS (SELECT 1 FROM payroll_detail WHERE absence_payroll_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有核定旷工的工资依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.public_attendance_version') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM public_attendance_version) THEN
      RAISE EXCEPTION '已保存公出出勤方案，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.public_attendance_event') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM public_attendance_event) THEN
      RAISE EXCEPTION '已有公出出勤启停记录，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='daily_attendance' AND column_name='public_result') THEN
    IF EXISTS (SELECT 1 FROM daily_attendance WHERE public_result IS NOT NULL OR public_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有公出处理后的日报或依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='attendance_month_summary' AND column_name='public_summary') THEN
    IF EXISTS (SELECT 1 FROM attendance_month_summary WHERE public_summary IS NOT NULL) THEN
      RAISE EXCEPTION '已有公出处理后的月报，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.payroll_tax_policy') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM payroll_tax_policy) THEN
      RAISE EXCEPTION '已保存个税规则，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF to_regclass('public.payroll_tax_input') IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM payroll_tax_input) THEN
      RAISE EXCEPTION '已保存员工个税资料，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='payroll_detail' AND column_name='tax_snapshot') THEN
    IF EXISTS (SELECT 1 FROM payroll_detail WHERE tax_snapshot IS NOT NULL) THEN
      RAISE EXCEPTION '已有工资个税计算依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='tax_ledger' AND column_name='tax_basis') THEN
    IF EXISTS (SELECT 1 FROM tax_ledger WHERE tax_basis IS NOT NULL) THEN
      RAISE EXCEPTION '已有新个税累计依据，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='tax_ledger' AND column_name='cumulative_tax_free') THEN
    IF EXISTS (SELECT 1 FROM tax_ledger WHERE cumulative_tax_free IS NOT NULL) THEN
      RAISE EXCEPTION '已有免税收入累计记录，请先核对旧版本兼容性；自动回退已暂停';
    END IF;
  END IF;
END $$;
