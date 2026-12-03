import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { scheduleApi, type GroupSchedulePreview } from '../api/schedule'
import { GroupDefaultSchedule } from '../components/GroupDefaultSchedule'

vi.mock('antd', async importOriginal => {
  const original = await importOriginal<typeof import('antd')>()
  const { default: dayjs } = await import('dayjs')
  return { ...original, DatePicker: { RangePicker: ({ onChange }: { onChange?: (value: unknown) => void }) => (
    <button type="button" onClick={() => onChange?.([dayjs('2026-12-01'), dayjs('2026-12-03')])}>选择日期</button>
  ) } }
})

afterEach(() => { cleanup(); vi.restoreAllMocks() })

const report: GroupSchedulePreview = {
  count: 1, can_confirm: true, digest: 'd'.repeat(64), rows: [{
    employee_id: 3, employee_name: '合成员工', group_name: '演示分组', shift_name: '演示白班', dates: ['2026-12-03'],
    statuses: [
      { date: '2026-12-01', scheduled: true, locked: false, pending_approval: true, approval_required: true, outside_employment: false },
      { date: '2026-12-02', scheduled: false, locked: true, pending_approval: false, approval_required: false, outside_employment: false },
    ], issue: null,
  }],
}
const employees = [{ id: 3, employee_no: 'A003', name: '合成员工' }]

async function fill() {
  const onSaved = vi.fn()
  render(<App><GroupDefaultSchedule employees={employees} onClose={vi.fn()} onSaved={onSaved} /></App>)
  const employee = await screen.findByRole('combobox', { name: '员工' })
  fireEvent.mouseDown(employee.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('A003 合成员工', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(screen.getByRole('button', { name: '选择日期' }))
  return onSaved
}

it('管理员查看实际分组、锁定和待批日期，再手动确认补排', async () => {
  const preview = vi.spyOn(scheduleApi, 'previewGroupDefaults').mockResolvedValue(report)
  const confirm = vi.spyOn(scheduleApi, 'confirmGroupDefaults').mockResolvedValue({ count: 1, message: '已补排 1 条班次' })
  const saved = await fill()
  const button = screen.getByRole('button', { name: '确认补排' })
  expect(button).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '核对分组和日期' }))
  expect(await screen.findByText('演示分组')).toBeInTheDocument()
  expect(screen.getByText('演示白班')).toBeInTheDocument()
  expect(screen.getByText('调班待审批 1 天')).toBeInTheDocument()
  expect(screen.getByText('已锁定 1 天')).toBeInTheDocument()
  expect(confirm).not.toHaveBeenCalled()
  fireEvent.click(button)
  await waitFor(() => expect(saved).toHaveBeenCalledOnce())
  const input = { employee_ids: [3], start_date: '2026-12-01', end_date: '2026-12-03' }
  expect(preview).toHaveBeenCalledWith(input)
  expect(confirm).toHaveBeenCalledWith(input, report.digest)
})

it('待核对的分组在网页不能保存', async () => {
  vi.spyOn(scheduleApi, 'previewGroupDefaults').mockResolvedValue({ ...report, can_confirm: false, count: 0,
    rows: [{ ...report.rows[0], group_name: null, shift_name: null, issue: '同一优先级有多个适用分组' }] })
  const confirm = vi.spyOn(scheduleApi, 'confirmGroupDefaults')
  await fill()
  fireEvent.click(screen.getByRole('button', { name: '核对分组和日期' }))
  expect(await screen.findByText('同一优先级有多个适用分组')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '确认补排' })).toBeDisabled()
  expect(confirm).not.toHaveBeenCalled()
})
