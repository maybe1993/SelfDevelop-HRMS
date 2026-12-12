import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import PortalPage from '../pages/PortalPage'
import AnnualPayExplanation, { type AnnualExplanation } from '../components/AnnualPayExplanation'

configure({ asyncUtilTimeout: 90000 })
const data = (): AnnualExplanation => ({ period: '2026-12', concentrated_amount: '0.00', regular_monthly_base: '0.00', daily_monthly_base: '50.00',
  applied_total: '400.00', carry_total: '600.00', message: '原待扣款和年度多发款分开核对，原税费保留。', recovery_total: '50.00', recovery_remaining: '20.00',
  applied: [{ source: { period: '2026-11', category: 'social_insurance', label: '原个人缴费垫付款', amount: '400.00' }, applied: '400.00' }],
  outstanding: [{ period: '2026-12', category: 'social_insurance', label: '本期公司垫付款', amount: '600.00' }],
  recoveries: [{ original_period: '2026-11', applied: '50.00', remaining_after: '20.00' }] })
const page = (value: AnnualExplanation = data(), visible = true) => <ConfigProvider locale={zhCN}><App><AnnualPayExplanation value={value} visible={visible} /></App></ConfigProvider>
const splitData = () => ({ period: '2026-11', concentrated_amount: '36666.67', regular_monthly_base: '8000.00',
  daily_monthly_base: '10000.00', applied_total: '0.00', carry_total: '0.00', message: '本期按各段任职核对集中发放。',
  employment_terms: [
    { start: '2026-11-01', end: '2026-11-20', amount: '6666.67' },
    { start: '2026-11-16', end: '2026-11-30', amount: '30000.00' },
  ] }) satisfies AnnualExplanation
const priorAdvances = [
  { category: 'social_insurance', amount: '531.25' },
  { category: 'housing_fund', amount: '175.50' },
] satisfies AnnualExplanation['prior_advances']
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('工资说明区分原缴费待扣和年度多发款，按原月份说明实际扣回及余额', () => {
  render(page())
  expect(screen.getByText('原待扣款本期扣回')).toBeInTheDocument()
  expect(screen.getByText('年度多发款本期扣回')).toBeInTheDocument()
  expect(screen.getByText('年度款剩余待收')).toBeInTheDocument()
  expect(screen.getByText('年度多发款原月份')).toBeInTheDocument()
  expect(screen.getByText('原个人缴费垫付款')).toBeInTheDocument()
  expect(screen.getByText('400.00元')).toBeInTheDocument(); expect(screen.getAllByText('50.00元').length).toBeGreaterThan(0)
  expect(screen.getByText('20.00元')).toBeInTheDocument()
})
it('无金额许可时新旧扣回说明和来源均隐藏，不泄露迟到的完整响应', () => {
  render(page(data(), false)); expect(screen.getByText('年度金额和扣回说明已隐藏。')).toBeInTheDocument()
  expect(screen.queryByText('400.00元')).not.toBeInTheDocument(); expect(screen.queryByText('50.00元')).not.toBeInTheDocument()
  expect(screen.queryByText('20.00元')).not.toBeInTheDocument(); expect(screen.queryByText('原个人缴费垫付款')).not.toBeInTheDocument()
  expect(screen.queryByText('年度多发款原月份')).not.toBeInTheDocument()
})
it('旧工资没有年度收回字段时仍按原保存依据展示，不假装存在零元收回', () => {
  const old = data(); delete old.recovery_total; delete old.recovery_remaining; delete old.recoveries
  render(page(old)); expect(screen.getByText('400.00元')).toBeInTheDocument()
  expect(screen.queryByText('年度多发款本期扣回')).not.toBeInTheDocument()
  expect(screen.queryByText('年度多发款原月份')).not.toBeInTheDocument()
  expect(screen.getByText('本期年度集中发放')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '各段任职的年度集中发放' })).not.toBeInTheDocument()
})

it('年度集中发放显示已返回的本期合计和各段金额，保留重叠的计薪日期', () => {
  render(page(splitData()))
  expect(screen.getByText('本期年度集中发放合计')).toBeInTheDocument()
  expect(screen.getByText('36666.67元')).toBeInTheDocument()
  const breakdown = within(screen.getByRole('region', { name: '各段任职的年度集中发放' }))
  const [, first, second] = breakdown.getAllByRole('row')
  expect(within(first).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['2026-11-01', '2026-11-20', '6666.67'])
  expect(within(second).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['2026-11-16', '2026-11-30', '30000.00'])
  expect(breakdown.getByText(/原任期的待扣款和退款由薪资专员单独核对。/)).toBeInTheDocument()
})

it('当前角色或服务器隐藏金额时，不显示任职计薪日期、合计和分段金额', () => {
  const value = splitData()
  const view = render(page(value))
  expect(screen.getByText('6666.67')).toBeInTheDocument()
  for (const hiddenPage of [page(value, false), page({ ...value, concentrated_amount: '***' })]) {
    view.rerender(hiddenPage)
    expect(screen.getByText('年度金额和扣回说明已隐藏。')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '各段任职的年度集中发放' })).not.toBeInTheDocument()
    expect(screen.queryByText(/2026-11-01|2026-11-16|36666\.67|6666\.67|30000\.00/)).not.toBeInTheDocument()
  }
})

it('分段工资日期异常时提示核对，保留本期合计并隐藏不完整的分段资料', () => {
  const value = splitData()
  value.employment_terms[1].end = '2026-11-31'
  render(page(value))
  expect(screen.getByText('各段任职的年度款资料需要薪资专员核对。')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '各段任职的年度集中发放' })).not.toBeInTheDocument()
  expect(screen.queryByText('6666.67')).not.toBeInTheDocument()
  expect(screen.getByText('36666.67元')).toBeInTheDocument()
})

it('原任期公司垫付和新任期待扣分开列出，原垫付金额不当作本次扣回', () => {
  render(page({ ...data(), employment_terms: splitData().employment_terms, prior_advances: priorAdvances }))
  const section = within(screen.getByRole('region', { name: '原任期公司垫付' }))
  expect(section.getByText('本次未再扣款。已归还款项的原记录保留，剩余款由薪资专员另行核对。')).toBeVisible()
  expect(section.getByRole('columnheader', { name: '原垫付金额（元）' })).toBeVisible()
  const [, social, housing] = section.getAllByRole('row')
  expect(within(social).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['个人社保', '531.25'])
  expect(within(housing).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['个人公积金', '175.50'])
  expect(screen.getByText('新任期待扣款本期扣回')).toBeVisible()
  expect(screen.getByText('新任期待扣款剩余金额')).toBeVisible()
  expect(screen.getByText('400.00元')).toBeVisible()
  expect(screen.getByText('600.00元')).toBeVisible()
  expect(section.queryByText(/400\.00|600\.00/)).not.toBeInTheDocument()
})

it('角色或服务器隐藏金额时，不显示迟到响应中的原任期垫付资料', () => {
  const value = { ...splitData(), prior_advances: priorAdvances }
  const view = render(page(value))
  expect(screen.getByText('531.25')).toBeVisible()
  for (const hiddenPage of [page(value, false), page({ ...value, concentrated_amount: '***' })]) {
    view.rerender(hiddenPage)
    expect(screen.getByText('年度金额和扣回说明已隐藏。')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '原任期公司垫付' })).not.toBeInTheDocument()
    expect(screen.queryByText(/531\.25|175\.50|本次未再扣款/)).not.toBeInTheDocument()
  }
})

it.each([{ name: '字段缺失', prior: undefined }, { name: '空数组', prior: [] }])('原任期垫付资料为$name时，保留已有工资说明', ({ prior }) => {
  render(page({ ...splitData(), prior_advances: prior }))
  expect(screen.getByText('原待扣款本期扣回')).toBeVisible()
  expect(screen.getByText('36666.67元')).toBeVisible()
  expect(screen.queryByRole('region', { name: '原任期公司垫付' })).not.toBeInTheDocument()
  expect(screen.queryByText(/原任期公司垫付资料需要/)).not.toBeInTheDocument()
})

it.each([
  { category: 'housing_fund', amount: '-175.50' },
  { category: 'invalid_category', amount: '175.50' },
])('原垫付资料不能核对时提示薪资专员，保留其余工资说明 %j', invalid => {
  const advances = [...priorAdvances, invalid] as AnnualExplanation['prior_advances']
  render(page({ ...splitData(), prior_advances: advances }))
  expect(screen.getByText('原任期公司垫付资料需要薪资专员核对。')).toBeVisible()
  expect(screen.getByText('36666.67元')).toBeVisible()
  expect(screen.queryByRole('region', { name: '原任期公司垫付' })).not.toBeInTheDocument()
  expect(screen.queryByText(/531\.25|175\.50|invalid_category/)).not.toBeInTheDocument()
})

it('员工本人打开已发工资条时，新增扣回公式显示中文且不会确认收到', async () => {
  const slip = { payslip_id: 31, detail_id: 21, period: '2026-12', status: 'locked', issued_at: '2026-12-01T00:00:00Z', acknowledged: false,
    gross_pay: '450.00', si_employee: '500.00', hf_employee: '100.00', tax: '0.00', net_pay: '0.00', final_net_pay: '0.00' }
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/my/payslips') return [slip] as never
    if (path === '/v1/payroll/my/payslips/21') return { ...slip, annual_explanation: { ...data(), prior_advances: priorAdvances }, items: [
      { code: 'RECOVERY', name: '年度多发款本期扣回', amount: '50.00', item_type: 'deduction', formula: 'annual_overpayment_repayment' },
    ], adjustments: [] } as never
    if (path.includes('/attendance/summary')) return { period: '2026-12', summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 }, days: [] } as never
    return (path.includes('/capabilities') ? { items: [] } : []) as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({} as never)
  render(<ConfigProvider locale={zhCN}><App><PortalPage user={{ user_id: 9, username: '合成员工', employee_id: 3, roles: ['custom'], permissions: ['portal:access'], field_visibility: {} }} /></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('tab', { name: '工资条' }))
  fireEvent.click(await screen.findByRole('button', { name: /明\s*细/ }))
  await screen.findByText('年度款剩余待收')
  // 明细内容先放入弹窗，等弹窗展开后再核对员工实际能看到的金额。
  await waitFor(() => {
    const advances = within(screen.getByRole('region', { name: '原任期公司垫付' }))
    expect(advances.getByText('531.25')).toBeVisible()
    expect(advances.getByText('175.50')).toBeVisible()
  }, { timeout: 8000 })
  expect(screen.getAllByText('年度多发款本期扣回').length).toBeGreaterThanOrEqual(2)
  expect(screen.queryByText('annual_overpayment_repayment')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('退还金额与年度扣回分列，旧工资没有退款时不补造零额', () => {
  const value = { ...data(), annual_refund_total: '20.00', annual_refund_remaining: '0.00', annual_refunds: [{ original_period: '2026-11', amount: '20.00', refund_after: '0.00' }] }
  const view = render(page(value)); expect(screen.getByText('年度多收款本期退还')).toBeInTheDocument()
  expect(screen.getByText('年度款剩余待退')).toBeInTheDocument(); expect(screen.getByText('退还对应原月份')).toBeInTheDocument()
  view.rerender(page(data())); expect(screen.queryByText('年度多收款本期退还')).not.toBeInTheDocument()
})
it('员工工资条退还以增加实发的中文项目显示，不出现双重负号或确认收到', async () => {
  const slip = { payslip_id: 31, detail_id: 21, period: '2026-12', status: 'locked', issued_at: '2026-12-01T00:00:00Z', acknowledged: false,
    gross_pay: '2000.00', si_employee: '600.00', hf_employee: '0.00', tax: '0.00', net_pay: '1020.00', final_net_pay: '1020.00' }
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/my/payslips') return [slip] as never
    if (path === '/v1/payroll/my/payslips/21') return { ...slip, annual_explanation: { ...data(), annual_refund_total: '20.00', annual_refund_remaining: '0.00' }, items: [
      { code: 'REFUND', name: '年度多收款本期退还', amount: '-20.00', item_type: 'deduction', formula: '-annual_recovery_refund' },
    ], adjustments: [] } as never
    if (path.includes('/attendance/summary')) return { period: '2026-12', summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 }, days: [] } as never
    return (path.includes('/capabilities') ? { items: [] } : []) as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({} as never)
  render(<ConfigProvider locale={zhCN}><App><PortalPage user={{ user_id: 9, username: '合成员工', employee_id: 3, roles: ['custom'], permissions: ['portal:access'], field_visibility: {} }} /></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('tab', { name: '工资条' })); fireEvent.click(await screen.findByRole('button', { name: /明\s*细/ }))
  await screen.findByText('+¥ 20.00')
  expect(screen.getAllByText('年度多收款本期退还').length).toBeGreaterThanOrEqual(2)
  expect(screen.queryByText('annual_recovery_refund')).not.toBeInTheDocument(); expect(screen.queryByText('-¥ -20.00')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
