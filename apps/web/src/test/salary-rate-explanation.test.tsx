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

  expect(screen.getByText('本期按每天 8 小时折算时薪。')).toBeInTheDocument()
  view.rerender(<SalaryRateExplanation value={{ day_count: {...dayCount, daily_work_hours: '7.50'} }} />)
  expect(screen.getByText('本期按每天 7.50 小时折算时薪。')).toBeInTheDocument()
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

const employmentTerms: NonNullable<SalaryRateBasis['employment_terms']> = [
  { start: '2026-11-16', end: '2026-11-27', workdays: 8, gross_base: '3837.85', attendance_reduction: '153.43', overtime_pay: '122.50' },
  { start: '2026-11-11', end: '2026-11-19', workdays: 7, gross_base: '3219.00', attendance_reduction: '0.00', overtime_pay: '0.00' },
]
const legacyRate: SalaryRateBasis = {
  attendance_proration: 'by_effective_date', weighted_monthly: '8765.43', workdays: 20,
  segments: [{ start: '2026-11-01', end: '2026-11-30', monthly: '9000.00', workdays: 20 }],
}

it('按返回顺序展示有计薪日期重叠的各段任职，实际发放和扣款以工资项目为准', () => {
  const view = render(<SalaryRateExplanation value={{ ...legacyRate, employment_terms: employmentTerms }} />)
  expect(screen.getByRole('heading', { name: '本期按任职分段计算' })).toBeInTheDocument()
  expect(screen.getByText(/社保、公积金和整月一次性项目只计一次。实际发放和扣款见工资项目。/)).toBeInTheDocument()
  expect(screen.getByRole('columnheader', { name: '按出勤折算的参考扣款（元）' })).toBeInTheDocument()
  const [, first, second] = screen.getAllByRole('row')
  expect(within(first).getAllByRole('cell').map(cell => cell.textContent)).toEqual([
    '2026-11-16', '2026-11-27', '8', '3837.85', '153.43', '122.50',
  ])
  expect(within(second).getAllByRole('cell').map(cell => cell.textContent)).toEqual([
    '2026-11-11', '2026-11-19', '7', '3219.00', '0.00', '0.00',
  ])
  expect(screen.getAllByRole('row')).toHaveLength(3)
  expect(screen.queryByRole('heading', { name: '本期月薪分段计算' })).not.toBeInTheDocument()
  expect(screen.queryByText(/8765\.43|除以/)).not.toBeInTheDocument()

  view.rerender(<SalaryRateExplanation value={legacyRate} />)
  expect(screen.getByRole('heading', { name: '本期月薪分段计算' })).toBeInTheDocument()
  expect(screen.getByText(/折算月薪为 8765.43 元/)).toBeInTheDocument()
})

it('工资金额隐藏时同时隐藏分段任职的日期和金额', () => {
  const value = { employment_terms: employmentTerms }
  const view = render(<SalaryRateExplanation value={value} />)
  expect(screen.getByText('3837.85')).toBeInTheDocument()
  view.rerender(<SalaryRateExplanation value={value} visible={false} />)
  expect(screen.queryByRole('heading', { name: '本期按任职分段计算' })).not.toBeInTheDocument()
  expect(screen.queryByText(/3837\.85|153\.43|122\.50|2026-11-16/)).not.toBeInTheDocument()
})

it.each<[string, unknown]>([
  ['不是数组', null],
  ['没有分段', []],
  ['日期不存在', [employmentTerms[0], { ...employmentTerms[1], end: '2026-11-31' }]],
  ['开始日期晚于结束日期', [{ ...employmentTerms[0], start: '2026-11-28' }]],
  ['工作日为负数', [{ ...employmentTerms[0], workdays: -1 }]],
  ['工作日不是整数', [{ ...employmentTerms[0], workdays: 1.5 }]],
  ['工资额不是金额字符串', [{ ...employmentTerms[0], gross_base: 3837.85 }]],
  ['缺少参考扣款', [{ ...employmentTerms[0], attendance_reduction: undefined }]],
  ['参考扣款无效', [{ ...employmentTerms[0], attendance_reduction: '待定' }]],
  ['加班费无效', [{ ...employmentTerms[0], overtime_pay: 'NaN' }]],
])('分段任职资料异常（%s）时提示核对', (_, terms) => {
  const value = { ...legacyRate, employment_terms: terms as SalaryRateBasis['employment_terms'] }
  render(<SalaryRateExplanation value={value} />)
  expect(screen.getByRole('alert')).toHaveTextContent('本期分段任职的工资资料需要薪资专员核对。')
  expect(screen.queryByRole('heading', { name: '本期月薪分段计算' })).not.toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})
