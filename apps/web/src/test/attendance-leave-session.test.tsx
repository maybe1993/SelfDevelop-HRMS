import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, type CurrentUser } from '../api/client'
import { schedulingApi, type CreditHistory, type LeaveQuotaRow, type MonthlyReportRow, type RecordDetail, type RecordRow } from '../api/scheduling'
import AttendanceRecordsPage from '../pages/AttendanceRecordsPage'
import AttendanceReportPage from '../pages/AttendanceReportPage'

const reader: CurrentUser = {
  user_id: 10, employee_id: null, username: '合成考勤账号', roles: ['configured'],
  permissions: ['attendance:read', 'leave:read', 'leave:write'],
}
const anotherReader: CurrentUser = { ...reader, user_id: 11 }
const attendanceOnly: CurrentUser = { ...reader, permissions: ['attendance:read'] }
const date = '2026-11-02'
const dailyPage = (user = reader) => <ConfigProvider locale={zhCN}><App><AttendanceRecordsPage user={user} /></App></ConfigProvider>
// 本组核对权限变化前后的可见内容。测试环境不播放月报弹窗过渡动画。
const reportPage = (user = reader) => <ConfigProvider locale={zhCN} theme={{ token: { motion: false } }}><App><AttendanceReportPage user={user} /></App></ConfigProvider>

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(finish => { resolve = finish })
  return { promise, resolve }
}

function dailyRow(id: number, name: string): RecordRow {
  return {
    id, employee_id: id, employee_name: name, employee_no: `TEST-${id}`, department_name: null, work_date: date,
    standard_minutes: 480, actual_minutes: 420, late_minutes: 0, early_leave_minutes: 0, leave_minutes: 60,
    workday_ot_minutes: 0, restday_ot_minutes: 0, holiday_ot_minutes: 0,
    is_absent: false, is_missing_punch: false, exceptions: null,
  }
}

function dailyDetail(record: RecordRow, label: string): RecordDetail {
  return {
    record: { ...record, shift_name: '合成白班' }, punches: [], specials: [],
    leaves: [{ id: 21, leave_type: 'family_care', leave_type_label: `${label}假别`, start_time: '15:00', end_time: '16:00', status: 'approved', reason: `${label}请假事由` }],
    specials_by_type: { overtime: [], business_trip: [], outing: [], compensatory: [
      { id: 22, start_date: date, end_date: date, hours: 1, reason: `${label}调休事由` },
    ] },
  }
}

async function openDailyRecord(name: string) {
  const row = await screen.findByRole('row', { name: new RegExp(name) })
  fireEvent.click(within(row).getByRole('button', { name: '详情' }))
}

function monthRow(name: string, leaveType: string): MonthlyReportRow {
  return {
    employee_id: 4, employee_name: name, employee_no: 'TEST-04', department_name: null,
    period: '2026-11', should_come_days: 21, actual_days: 20, late_minutes: 0, early_leave_minutes: 0,
    workday_ot_minutes: 0, restday_ot_minutes: 0, holiday_ot_minutes: 0, absent_days: 0, missing_punch_days: 0,
    leave_days_by_type: { [leaveType]: 1 },
  }
}

function quota(id: number, label: string): LeaveQuotaRow {
  return {
    id, employee_id: id, employee_name: `${label}员工`, leave_type: 'rest', leave_type_label: `${label}调休余额`,
    year: 2026, granted_days: 2, used_days: 1, reserved_days: 0, remaining_days: 1, source: 'overtime', remark: null,
  }
}

function credit(ruleName: string): CreditHistory {
  return { items: [{ id: 2, work_date: date, effective_minutes: 60, rule_name: ruleName,
    rule_version: null, compensatory_ratio: 1, changed_minutes: '60', credited_minutes: '60', created_at: date }] }
}

function http401() { return { ok: false, status: 401 } as Response }

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it.each([true, false])('日报同一查询返回 401 时清空已开详情，迟到详情也无法恢复（明细先返回 %s）', async detailFirst => {
  const row = dailyRow(1, '原日报员工')
  const detail = deferred<RecordDetail>()
  const rejectedRefresh = deferred<Response>()
  const realRecords = schedulingApi.records
  vi.spyOn(schedulingApi, 'records').mockResolvedValueOnce({ total: 1, items: [row] }).mockImplementation(realRecords)
  vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0, items: [] })
  vi.spyOn(schedulingApi, 'recordDetail').mockReturnValue(detail.promise)
  vi.stubGlobal('fetch', vi.fn().mockReturnValue(rejectedRefresh.promise))
  const old = dailyDetail(row, '旧')
  render(dailyPage())
  await openDailyRecord(row.employee_name!)
  fireEvent.click(screen.getByRole('button', { name: /刷\s*新/ }))
  if (detailFirst) {
    await act(async () => detail.resolve(old))
    expect(await screen.findByText('旧请假事由')).toBeVisible()
    expect(screen.getByText('旧调休事由')).toBeVisible()
  }
  await act(async () => rejectedRefresh.resolve(http401()))
  await screen.findByText('登录状态已失效，请重新登录')
  if (!detailFirst) await act(async () => detail.resolve(old))
  expect(screen.queryByText('旧请假事由')).not.toBeInTheDocument()
  expect(screen.queryByText('旧调休事由')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

it.each([
  { label: '切换账号', user: anotherReader, canReadLeave: true },
  { label: '收回请假查看权限', user: attendanceOnly, canReadLeave: false },
])('日报已打开请假和调休详情时$label，已展开和迟到的旧内容都清除', async ({ user, canReadLeave }) => {
  const first = dailyRow(1, '先打开的员工')
  const second = dailyRow(2, '后打开的员工')
  const fresh = dailyRow(3, '当前范围的员工')
  const pending = deferred<RecordDetail>()
  vi.spyOn(schedulingApi, 'records')
    .mockResolvedValueOnce({ total: 2, items: [first, second] }).mockResolvedValue({ total: 1, items: [fresh] })
  vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0, items: [] })
  vi.spyOn(schedulingApi, 'recordDetail').mockImplementation(id => {
    if (id === first.id) return pending.promise
    return Promise.resolve(id === second.id ? dailyDetail(second, '已展开旧') : dailyDetail(fresh, '当前'))
  })

  const view = render(dailyPage())
  await openDailyRecord(first.employee_name!)
  await openDailyRecord(second.employee_name!)
  expect(await screen.findByText('已展开旧请假事由')).toBeVisible()
  expect(screen.getByText('已展开旧调休事由')).toBeVisible()
  view.rerender(dailyPage(user))
  await screen.findByText(fresh.employee_name!)
  await act(async () => pending.resolve(dailyDetail(first, '迟到旧')))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByText(/已展开旧|迟到旧/)).not.toBeInTheDocument()
  await openDailyRecord(fresh.employee_name!)
  await screen.findByRole('dialog')
  if (canReadLeave) expect(await screen.findByText('当前请假事由')).toBeVisible()
  else {
    expect(screen.queryByText('当前请假事由')).not.toBeInTheDocument()
    expect(screen.queryByText('当前调休事由')).not.toBeInTheDocument()
  }
})

it('月报按新条件查询后只显示新假别，先发后到的旧结果不覆盖', async () => {
  const old = deferred<Awaited<ReturnType<typeof schedulingApi.monthlyReport>>>()
  const read = vi.spyOn(schedulingApi, 'monthlyReport').mockReturnValueOnce(old.promise)
    .mockResolvedValue({ period: '2026-11', items: [monthRow('当前月报员工', '当前假别')] })
  render(reportPage())
  await waitFor(() => expect(read).toHaveBeenCalledTimes(1))
  const search = screen.getByPlaceholderText('姓名 / 工号')
  fireEvent.change(search, { target: { value: '当前' } })
  fireEvent.keyDown(search, { key: 'Enter', code: 'Enter', keyCode: 13 })
  expect(await screen.findByText('当前假别: 1')).toBeVisible()
  await act(async () => old.resolve({ period: '2026-11', items: [monthRow('旧月报员工', '旧月报假别')] }))
  expect(screen.getByText('当前假别: 1')).toBeVisible()
  expect(screen.queryByText('旧月报假别: 1')).not.toBeInTheDocument()
})

it.each([
  { label: '切换账号', user: anotherReader, canReadLeave: true },
  { label: '收回请假查看权限', user: attendanceOnly, canReadLeave: false },
])('月报已打开调休转入时$label，旧调休和假别清除', async ({ user, canReadLeave }) => {
  vi.spyOn(schedulingApi, 'monthlyReport')
    .mockResolvedValueOnce({ period: '2026-11', items: [monthRow('旧月报员工', '旧月报假别')] })
    .mockResolvedValue({ period: '2026-11', items: [monthRow('当前月报员工', '当前假别')] })
  const oldQuota = quota(2, '旧')
  const readQuotas = vi.spyOn(schedulingApi, 'leaveQuotas').mockResolvedValue({ items: [oldQuota] })
  vi.spyOn(schedulingApi, 'overtimeCredits').mockResolvedValue(credit('旧转入规则'))
  const view = render(reportPage())
  await screen.findByText('旧月报假别: 1')
  fireEvent.click(screen.getByText('假期额度'))
  fireEvent.click(await screen.findByRole('button', { name: '查看转入记录' }))
  // 表格节点先插入，弹窗打开后才可见。先确认原资料确实展示，再切换账号或撤权。
  await waitFor(() => {
    const dialog = screen.getByRole('dialog')
    expect(dialog).toBeVisible()
    expect(within(dialog).getByText('旧转入规则')).toBeVisible()
  }, { timeout: 20_000, interval: 150 })

  view.rerender(reportPage(user))
  await screen.findByText('当前月报员工')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByText('旧转入规则')).not.toBeInTheDocument()
  expect(screen.queryByText('旧调休余额')).not.toBeInTheDocument()
  expect(screen.queryByText('旧月报假别: 1')).not.toBeInTheDocument()
  if (canReadLeave) expect(screen.getByText('当前假别: 1')).toBeVisible()
  else {
    expect(screen.getByText('无权查看请假明细')).toBeVisible()
    expect(screen.queryByText('当前假别: 1')).not.toBeInTheDocument()
    fireEvent.click(screen.getByText('假期额度'))
    await screen.findByText('当前账号无权查看假期额度。')
    expect(readQuotas).toHaveBeenCalledTimes(1)
  }
})

it('月报历史额度的确认弹窗收到 401 时清空旧请假和额度明细', async () => {
  vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({ period: '2026-11', items: [monthRow('月报员工', '旧假别')] })
  const oldQuota = quota(2, '旧')
  vi.spyOn(schedulingApi, 'leaveQuotas').mockResolvedValue({ items: [oldQuota] })
  vi.spyOn(schedulingApi, 'previewQuotaReview').mockResolvedValue({
    quota_id: oldQuota.id, year: 2026, granted_days: '2', used_days: '1', reserved_days: '0',
    managed_used_days: '0', managed_reserved_days: '0', preview_token: 'a'.repeat(64),
    needs_review: true, last_confirmed_days: null,
    records: [{ id: 8, start_date: date, end_date: date, start_minute: 540, end_minute: 600, recorded_days: '0.5' }],
    reviews: [],
  })
  const fetch = vi.fn().mockResolvedValue(http401())
  vi.stubGlobal('fetch', fetch)
  render(reportPage())
  await screen.findByText('旧假别: 1')
  fireEvent.click(screen.getByText('假期额度'))
  fireEvent.click(await screen.findByRole('button', { name: '核对旧账' }))
  await screen.findByText('本年度涉及的旧请假记录（记录天数仅供参考，未自动重算）')
  fireEvent.change(await screen.findByLabelText('核对后的历史已用天数'), { target: { value: '0.5' } })
  fireEvent.change(screen.getByLabelText('核对依据'), { target: { value: '合成旧请假核对说明' } })
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByRole('button', { name: '查看确认内容' }))
  fireEvent.click(await screen.findByRole('button', { name: '确认保存' }))
  await screen.findByText('登录状态已失效，请重新登录')
  expect(fetch).toHaveBeenCalledOnce()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByText(/本年度涉及的旧请假记录|旧调休余额|合成旧请假核对说明/)).not.toBeInTheDocument()
})

it.each([404, 200])('人员范围改变后重新读取日报（%s），旧假别和事由清除', async status => {
  const row = dailyRow(1, '原部门日报员工')
  const list = vi.spyOn(schedulingApi, 'records').mockResolvedValueOnce({ total: 1, items: [row] })
  if (status === 404) list.mockRejectedValueOnce(new ApiError(404, { code: 'NOT_FOUND', message: '请按新范围查询' }))
  else list.mockResolvedValueOnce({ total: 0, items: [] })
  vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0, items: [] })
  vi.spyOn(schedulingApi, 'recordDetail').mockResolvedValue(dailyDetail(row, '原部门'))
  render(dailyPage())
  const refresh = await screen.findByRole('button', { name: /刷\s*新/ })
  await openDailyRecord(row.employee_name!)
  expect(await screen.findByText('原部门假别')).toBeVisible()
  expect(screen.queryByText('family_care')).not.toBeInTheDocument()
  expect(screen.getByText('原部门请假事由')).toBeVisible()
  fireEvent.click(refresh)
  await waitFor(() => {
    expect(list).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('原部门请假事由')).not.toBeInTheDocument()
    expect(screen.queryByText('原部门假别')).not.toBeInTheDocument()
    expect(screen.queryByText('原部门调休事由')).not.toBeInTheDocument()
    expect(screen.queryByText('原部门日报员工')).not.toBeInTheDocument()
  })
})

it.each([404, 200])('人员范围改变后刷新额度（%s），不再展示原转入记录', async status => {
  vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({ period: '2026-11', items: [] })
  const list = vi.spyOn(schedulingApi, 'leaveQuotas').mockResolvedValueOnce({ items: [quota(2, '原部门')] })
  if (status === 404) list.mockRejectedValueOnce(new ApiError(404, { code: 'NOT_FOUND', message: '请按新范围查询' }))
  else list.mockResolvedValueOnce({ items: [] })
  vi.spyOn(schedulingApi, 'overtimeCredits').mockResolvedValue(credit('原部门转入规则'))
  render(reportPage())
  fireEvent.click(await screen.findByText('假期额度'))
  const button = await screen.findByRole('button', { name: '查看转入记录' })
  const refresh = screen.getByRole('button', { name: /刷\s*新/ })
  fireEvent.click(button)
  await waitFor(() => {
    expect(within(screen.getByRole('dialog')).getByText('原部门转入规则')).toBeVisible()
  }, { timeout: 20_000, interval: 150 })
  fireEvent.click(refresh)
  await waitFor(() => {
    expect(list).toHaveBeenCalledTimes(2)
    expect(screen.queryByText(/原部门调休余额|原部门转入规则/)).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
