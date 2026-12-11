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
