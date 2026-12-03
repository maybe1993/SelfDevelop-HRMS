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

async function selectPeriod(canConfirm = false) {
  vi.spyOn(api, 'get').mockResolvedValue(null)
  render(<ComprehensiveHoursPreview rules={[rule]} employees={people} peopleReady canConfirm={canConfirm} />)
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

it('欠五小时且调休可扣三小时，管理员看到余下两小时结转并能回看确认结果', async () => {
  const result = { ...base, source_digest: 'a'.repeat(64), available_actions: ['settle'], difference_minutes: -300,
    carry_in_minutes: 0, settlement_balance_minutes: -300, expected_comp_debit_minutes: 180,
    expected_comp_credit_minutes: 0, expected_salary_minutes: 0, expected_carry_out_minutes: -120 }
  const saved = { ...result, id: 18, action: 'settle', reason: '已核对调休余额', actor_name: '考勤管理员',
    confirmed_at: '2026-12-03T00:00:00Z', carry_out_minutes: -120, comp_debit_minutes: 180, comp_credit_minutes: 0, salary_minutes: 0 }
  const post = vi.spyOn(api, 'post').mockResolvedValueOnce(result).mockResolvedValueOnce(saved)
  await selectPeriod(true)
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '本期工时怎样处理' }))
  fireEvent.click(await screen.findByText('按员工方案结清', { selector: '.ant-select-item-option-content' }))
  expect(screen.getByText(/本次扣除调休 3 小时/)).toHaveTextContent('欠 2 小时')
  const button = screen.getByRole('button', { name: '确认本期处理结果' })
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText('处理说明'), { target: { value: '已核对调休余额' } })
  fireEvent.click(button)
  expect(await screen.findByText('转入下期')).toBeInTheDocument()
  expect(screen.getByText('欠 2 小时')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '确认本期处理结果' })).toBeNull()
  expect(post).toHaveBeenLastCalledWith('/v1/attendance/settings/comprehensive-hours/3/period-confirm',
    { employee_id: 8, month: '2026-11', reason: '已核对调休余额', action: 'settle', source_digest: result.source_digest })
})

it('只读账号可查看抵上期后三小时欠额已扣除，本期只剩两小时', async () => {
  vi.spyOn(api, 'post').mockResolvedValue({ ...base, difference_minutes: 300, source_digest: 'b'.repeat(64),
    available_actions: ['carry', 'settle'], carry_in_minutes: -180, settlement_balance_minutes: 120 })
  await selectPeriod()
  expect(await screen.findByText(/上期结转：欠 3 小时/)).toHaveTextContent('多出 2 小时')
  expect(screen.queryByLabelText('本期工时怎样处理')).toBeNull()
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
