import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen } from '@testing-library/react'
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
})

it('员工本人打开已发工资条时，新增扣回公式显示中文且不会确认收到', async () => {
  const slip = { payslip_id: 31, detail_id: 21, period: '2026-12', status: 'locked', issued_at: '2026-12-01T00:00:00Z', acknowledged: false,
    gross_pay: '450.00', si_employee: '500.00', hf_employee: '100.00', tax: '0.00', net_pay: '0.00', final_net_pay: '0.00' }
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/my/payslips') return [slip] as never
    if (path === '/v1/payroll/my/payslips/21') return { ...slip, annual_explanation: data(), items: [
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
  expect(screen.getAllByText('年度多发款本期扣回').length).toBeGreaterThanOrEqual(2)
  expect(screen.queryByText('annual_overpayment_repayment')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
