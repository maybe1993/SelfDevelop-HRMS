import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { AttendancePeriodReviewPanel } from '../components/AttendancePeriodReviewPanel'
import { MyAttendancePeriodReviews } from '../components/MyAttendancePeriodReviews'
import { periodReviewApi, type PeriodReview } from '../api/attendance-period-reviews'
import type { CurrentUser } from '../api/client'

const published: PeriodReview = { id: 5, revision_id: 11, previous_revision_id: null,
  employee_id: 3, employee_name: '演示员工', start_date: '2026-11-01', end_date: '2026-11-30',
  deadline: '2026-12-05', published_at: '2026-12-01T03:00:00Z', publication_reason: '月末核对',
  state: 'waiting', can_respond: true, response: null, decision: null,
  summary: { scheduled_minutes: 480, actual_minutes: 420, leave_minutes: 60,
    overtime_minutes: 0, late_minutes: 0, early_leave_minutes: 0, missing_punch_days: 0, absent_days: 0, days: 1 } }

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('员工查看摘要并填写异议，发送当前版本和原因', async () => {
  vi.spyOn(periodReviewApi, 'mine').mockResolvedValue({ items: [published], total: 1 })
  const response = { id: 9, action: 'feedback' as const, comment: '11月3日已补卡', at: published.published_at }
  const send = vi.spyOn(periodReviewApi, 'respond').mockResolvedValue({
    ...published, state: 'feedback', can_respond: false, response,
  })
  render(<App><MyAttendancePeriodReviews /></App>)
  expect(await screen.findByText('420 分钟')).toBeVisible()
  expect(screen.getByText('原统计迟到／早退')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '提出异议' }))
  const dialog = within(await screen.findByRole('dialog'))
  expect(dialog.getByRole('button', { name: '提交异议' })).toBeDisabled()
  fireEvent.change(dialog.getByRole('textbox', { name: '异议说明' }), { target: { value: '11月3日已补卡' } })
  fireEvent.click(dialog.getByRole('button', { name: '提交异议' }))
  await waitFor(() => expect(send).toHaveBeenCalledWith(5, {
    revision_id: 11, action: 'feedback', comment: '11月3日已补卡',
  }))
  expect(await screen.findByText(/员工异议.*11月3日已补卡/)).toBeVisible()
  expect(screen.queryByRole('button', { name: '确认考勤' })).not.toBeInTheDocument()
})

it('负责本部门的考勤管理员能查看到期名单并保存逐人决定', async () => {
  const row: PeriodReview = { ...published, state: 'overdue', can_respond: false, can_decide: true }
  const load = vi.spyOn(periodReviewApi, 'list').mockResolvedValue({ items: [row], total: 1 })
  const decide = vi.spyOn(periodReviewApi, 'decide').mockResolvedValue({
    ...row, state: 'kept', can_decide: false, decision: { id: 3, action: 'keep', reason: '待核对原资料',
      lock_id: null, reused_lock: false, at: row.published_at },
  })
  const user: CurrentUser = { user_id: 3, username: 'test', employee_id: 3, roles: [],
    permissions: ['attendance:read','attendance:write'], is_super: false, data_scope_unrestricted: false }
  render(<App><AttendanceAccessProvider user={user}>
    <AttendancePeriodReviewPanel employees={[{ id: 3, name: '演示员工' }]} />
  </AttendanceAccessProvider></App>)
  await screen.findByText('到期未确认')
  fireEvent.click(screen.getByRole('checkbox', { name: '只看到期未确认及异议' }))
  await waitFor(() => expect(load).toHaveBeenCalledWith(true, 1))
  fireEvent.click(await screen.findByRole('button', { name: /办\s*理/ }))
  const dialog = within(await screen.findByRole('dialog'))
  await waitFor(() => expect(dialog.getByText('保留现状')).toBeVisible(), { timeout: 15000 })
  fireEvent.mouseDown(dialog.getByRole('combobox').closest('.ant-select')!.querySelector('.ant-select-selector')!)
  await waitFor(() => expect(screen.getByText('保留现状', { selector: '.ant-select-item-option-content' })).toBeVisible(), { timeout: 15000 })
  expect(screen.queryByText('锁定本期考勤')).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('保留现状', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(dialog.getByRole('textbox', { name: '办理原因' }), { target: { value: '待核对原资料' } })
  fireEvent.click(dialog.getByRole('button', { name: '保存决定' }))
  await waitFor(() => expect(decide).toHaveBeenCalledWith(5, {
    revision_id: 11, response_id: null, action: 'keep', reason: '待核对原资料',
  }))
})

it('周期确认分开看实际分钟和超宽限天数，未记录的时长不当成零', async () => {
  const summary = { ...published.summary, late_minutes: 3, early_leave_minutes: 4,
    punctuality: { actual_late_minutes: 8, late_days: 1, early_leave_days: 0 } }
  vi.spyOn(periodReviewApi, 'mine').mockResolvedValue({ items: [{ ...published, summary }], total: 1 })
  render(<App><MyAttendancePeriodReviews /></App>)
  expect(await screen.findByText('已记录的实际迟到 8 分钟，早退 无记录')).toBeVisible()
  expect(screen.getByText(/迟到异常 1 天，早退异常 0 天/)).toBeVisible()
  expect(screen.queryByText('3／4 分钟')).not.toBeInTheDocument()
})
