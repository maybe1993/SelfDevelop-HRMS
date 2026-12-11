import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { SalaryRateExplanation, type SalaryRateBasis } from '../components/SalaryRateExplanation'

afterEach(cleanup)

it('只有一档月薪时也能核对首末月按 21.75 天扣缺勤', () => {
  const value = { segments: [], attendance_proration: 'by_effective_date' }
  const view = render(<SalaryRateExplanation value={value} />)
  expect(screen.getByRole('heading', {name:'固定工资怎样核算缺勤'})).toBeInTheDocument()
  expect(screen.getByText(/除以 21.75，乘以缺勤天数扣款/)).toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  view.rerender(<SalaryRateExplanation value={value} visible={false} />)
  expect(screen.queryByText(/缺勤当天的月薪/)).not.toBeInTheDocument()
})

it('按留存的折算天数显示缺勤公式，单独的折算依据无需分段资料', () => {
  const dayCount = {
    mode: 'scheduled_days' as const, days: '23', start_date: '2026-11-21', end_date: '2026-12-20',
    schedule_basis: [{ shift_id: 99231, name: '合成原始排班明细' }],
  }
  const view = render(<SalaryRateExplanation value={{
    day_count: dayCount, attendance_proration: 'by_effective_date', segments: [],
  }} />)
  expect(screen.getByRole('heading', { name: '工资折算依据' })).toBeInTheDocument()
  expect(screen.getByText('折算方式：排班天数')).toBeInTheDocument()
  expect(screen.getByText('考勤期间：2026-11-21 至 2026-12-20')).toBeInTheDocument()
  expect(screen.getByText('折算天数：23 天')).toBeInTheDocument()
  expect(screen.getByText(/除以 23，乘以缺勤天数扣款/)).toBeInTheDocument()
  expect(screen.queryByText(/除以 21.75/)).not.toBeInTheDocument()
  expect(screen.queryByText(/scheduled_days|99231|合成原始排班明细/)).not.toBeInTheDocument()

  view.rerender(<SalaryRateExplanation value={{ day_count: dayCount }} />)
  expect(screen.getByRole('heading', { name: '工资折算依据' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: '本期月薪分段计算' })).not.toBeInTheDocument()

  view.rerender(<SalaryRateExplanation value={{
    day_count: dayCount, fixed_tail_day_count: '21.75', attendance_proration: 'by_effective_date', segments: [],
  }} />)
  expect(screen.getByText('跨月离职的固定工资尾款按 21.75 天折算。')).toBeInTheDocument()
  expect(screen.getByText(/除以 21.75，乘以缺勤天数扣款/)).toBeInTheDocument()
  view.rerender(<SalaryRateExplanation value={{ day_count: dayCount }} visible={false} />)
  expect(screen.queryByRole('heading', { name: '工资折算依据' })).not.toBeInTheDocument()
  expect(screen.queryByText(/排班天数|23 天/)).not.toBeInTheDocument()
})

it('显示已留存的加班费倍率和调休比例，并沿用工资金额权限', () => {
  const value: SalaryRateBasis = {
    segments: [],
    overtime_compensation: [
      { day: '2026-11-02', scene: 'restday', effective_minutes: 60, pay_mode: 'compensatory', ratio: '1.5' },
      { day: '2026-11-16', scene: 'workday', effective_minutes: 90, pay_mode: 'ot_pay', ratio: '2.5' },
    ],
  }
  const view = render(<SalaryRateExplanation value={value} />)
  expect(screen.getByRole('heading', { name: '已留存倍率的加班记录' })).toBeInTheDocument()
  const leave = within(screen.getByRole('row', { name: /2026-11-02/ }))
  expect(leave.getByText('休息日')).toBeInTheDocument()
  expect(leave.getByText('60')).toBeInTheDocument()
  expect(leave.getByText('转调休')).toBeInTheDocument()
  expect(leave.getByText('1.5 倍')).toBeInTheDocument()
  const paid = within(screen.getByRole('row', { name: /2026-11-16/ }))
  expect(paid.getByText('工作日')).toBeInTheDocument()
  expect(paid.getByText('90')).toBeInTheDocument()
  expect(paid.getByText('发加班费')).toBeInTheDocument()
  expect(paid.getByText('2.5 倍')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  view.rerender(<SalaryRateExplanation value={value} visible={false} />)
  expect(screen.queryByText('2.5 倍')).not.toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})
