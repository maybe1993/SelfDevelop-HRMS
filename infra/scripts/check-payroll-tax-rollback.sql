-- 只读检查：旧程序不认识新的个税依据，已有新记录时暂停自动回退。
DO $$
BEGIN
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
