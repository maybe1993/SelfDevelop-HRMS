import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { ComprehensiveHoursPreview } from '../components/ComprehensiveHoursPreview'

const rule = { id: 3, name: '生产一组', status: 'active', scope_type: 'employee', scope_values: [8] }
const people = [{ id: 8, name: '员工甲' }, { id: 9, name: '员工乙' }]
const base = { start_date: '2026-11-01', end_date: '2026-11-30', status: 'ready',
  standard_minutes: 600, actual_minutes: 1200, difference_minutes: 600, paid_overtime_minutes: 0,
  comp_overtime_minutes: 120, remaining_excess_minutes: 480, issues: [] }

afterEach(() => vi.restoreAllMocks())

async function selectPeriod() {
  render(<ComprehensiveHoursPreview rules={[rule]} employees={people} peopleReady />)
  fireEvent.mouseDown(screen.getByLabelText('综合工时方案'))
  fireEvent.click(await screen.findByText('生产一组', { selector: '.ant-select-item-option-content' }))
  fireEvent.mouseDown(screen.getByLabelText('核对员工'))
  expect(screen.queryByText('员工乙', { selector: '.ant-select-item-option-content' })).toBeNull()
  fireEvent.click(await screen.findByText('员工甲', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(screen.getByLabelText('周期内的月份'), { target: { value: '2026-11' } })
  fireEvent.click(screen.getByRole('button', { name: '查看周期工时' }))
}

it('列出超出的工时、已转调休及剩余工时', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue(base)
  await selectPeriod()
  expect(await screen.findByText('超出 10 小时')).toBeInTheDocument()
  expect(screen.getByText('8 小时')).toBeInTheDocument()
  expect(screen.getByText('2 小时')).toBeInTheDocument()
  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledWith('/v1/attendance/settings/comprehensive-hours/3/period-preview',
    { month: '2026-11', employee_id: 8 })
})

it('待核对时显示原因，换月后忽略上次的迟到回复', async () => {
  let finish!: () => void
  const post = vi.spyOn(api, 'post').mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(base) }))
    .mockResolvedValue({ ...base, status: 'needs_review', difference_minutes: null, actual_minutes: null,
      paid_overtime_minutes: null, comp_overtime_minutes: null, remaining_excess_minutes: null, issues: ['请核对缺少的日报'] })
  await selectPeriod()
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  fireEvent.change(screen.getByLabelText('周期内的月份'), { target: { value: '2026-12' } })
  await act(async () => finish())
  expect(screen.queryByText('超出 10 小时')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '查看周期工时' }))
  expect(await screen.findByText('请核对缺少的日报')).toBeInTheDocument()
  expect(screen.queryByText('与标准工时相同')).toBeNull()
})
