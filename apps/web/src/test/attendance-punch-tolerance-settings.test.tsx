import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError, api } from '../api/client'
import AttendanceSettingsPage from '../pages/AttendanceSettingsPage'
import { attendanceTestWriter } from './attendanceTestRender'

const base = '/v1/attendance/settings/punch-tolerances'
const eligible = (start: string, end: string) => `${base}/eligible-employees?start_date=${start}&end_date=${end}`
const staff = [
  { id: 11, employee_no: 'E011', name: '合成员工甲' },
  { id: 23, employee_no: 'E023', name: '合成员工乙' },
]
const draft = {
  name: '节后班次宽限', employee_ids: [11, 23], start_date: '2026-01-01', end_date: '2027-01-01',
  late_tolerance: 5, early_tolerance: 1440,
}
const rule = { ...draft, id: 8, status: 'draft' }

function settings(permissions = attendanceTestWriter.permissions) {
  return <App><AttendanceSettingsPage user={{ ...attendanceTestWriter, permissions, data_scope_unrestricted: false }} /></App>
}

async function openTab() {
  fireEvent.click(await screen.findByRole('tab', { name: '迟到早退宽限' }))
}

async function openDraft() {
  const button = await screen.findByRole('button', { name: '新建宽限规则' })
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(button)
  return within(await screen.findByRole('dialog'))
}

function change(dialog: ReturnType<typeof within>, name: string, value: string) {
  fireEvent.change(dialog.getByLabelText(name), { target: { value } })
}

async function openEmployeeOptions(dialog: ReturnType<typeof within>) {
  const input = dialog.getByLabelText('适用员工')
  await waitFor(() => expect(input).toBeEnabled())
  fireEvent.mouseDown(input)
}

async function chooseEmployees(dialog: ReturnType<typeof within>, people = staff) {
  await openEmployeeOptions(dialog)
  for (const person of people) {
    fireEvent.click(await screen.findByText(`${person.name}（${person.employee_no}）`, { selector: '.ant-select-item-option-content' }))
  }
}

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === base) return [rule]
    if (path.startsWith(`${base}/eligible-employees?`)) return staff
    if (path.startsWith('/v1/staff-options/attendance?')) return { total: staff.length, items: staff }
    if (path.endsWith('/capabilities')) return { version: 1, items: [] }
    return []
  })
  vi.spyOn(api, 'post').mockRejectedValue(new Error('unexpected request'))
})

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it.each([
  { permissions: ['attendance:read'], create: false, execute: false },
  { permissions: ['attendance:read', 'attendance:write'], create: true, execute: false },
  { permissions: ['attendance:read', 'attendance:calculate'], create: false, execute: false },
  { permissions: attendanceTestWriter.permissions, create: true, execute: true },
])('仅按考勤查看、维护和重算授权显示对应操作（$permissions）', async ({ permissions, create, execute }) => {
  render(settings(permissions))
  await openTab()
  const row = within(await screen.findByRole('row', { name: /节后班次宽限/ }))
  expect(row.getByText('合成员工甲（E011）、合成员工乙（E023）')).toBeInTheDocument()
  expect(row.getByText('草稿')).toBeInTheDocument()
  expect(screen.getByText(/迟到 5 分钟仍记 5 分钟，但不标异常/)).toHaveTextContent('迟到 8 分钟则标记异常，仍记 8 分钟')
  expect(!!screen.queryByRole('button', { name: '新建宽限规则' })).toBe(create)
  expect(!!row.queryByRole('button', { name: '启用规则' })).toBe(execute)
  expect(api.post).not.toHaveBeenCalled()
})

it('没有考勤查看权限时不显示页签或读取宽限规则', async () => {
  render(settings(['attendance:write', 'attendance:calculate']))
  await screen.findByRole('tab', { name: '工作日历' })
  expect(screen.queryByRole('tab', { name: '迟到早退宽限' })).not.toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalledWith(base)
})

it('明确选人，校验起止日期和分钟数后保存草稿，失败保留输入', async () => {
  const otherGet = vi.mocked(api.get).getMockImplementation()!
  vi.mocked(api.get).mockImplementation(async path => path === base ? [] : otherGet(path))
  vi.mocked(api.post)
    .mockRejectedValueOnce(new ApiError(409, { code: 'CONFLICT', message: '当前日期已有宽限规则，请核对。' }))
    .mockResolvedValueOnce(rule)
  render(settings())
  await openTab()
  const dialog = await openDraft()
  const submitButton = dialog.getByRole('button', { name: '保存草稿' })
  expect(dialog.getByLabelText('适用员工')).toBeDisabled()
  change(dialog, '规则名称', draft.name)
  change(dialog, '排班开始日期', draft.start_date)
  expect(api.get).not.toHaveBeenCalledWith(eligible(draft.start_date, ''))
  change(dialog, '排班结束日期', '2025-12-31')
  await waitFor(() => expect(dialog.getByText('结束日期不能早于开始日期。')).toBeVisible(), { timeout: 10000 })
  expect(submitButton).toBeDisabled()
  expect(api.get).not.toHaveBeenCalledWith(eligible(draft.start_date, '2025-12-31'))
  change(dialog, '排班结束日期', '2027-01-02')
  expect(submitButton).toBeDisabled()
  expect(api.get).not.toHaveBeenCalledWith(eligible(draft.start_date, '2027-01-02'))
  await waitFor(() => expect(dialog.getByText('适用排班日期最多 366 天。')).toBeVisible(), { timeout: 10000 })
  fireEvent.click(submitButton)
  expect(api.post).not.toHaveBeenCalled()

  change(dialog, '排班结束日期', draft.end_date)
  await waitFor(() => expect(dialog.getByLabelText('适用员工')).toBeEnabled())
  expect(api.get).toHaveBeenCalledWith(eligible(draft.start_date, draft.end_date))
  await waitFor(() => expect(dialog.getByText('请至少选择一名员工。')).toBeVisible(), { timeout: 10000 })
  const submit = () => fireEvent.click(submitButton)
  expect(submitButton).toBeDisabled()
  submit()
  expect(api.post).not.toHaveBeenCalled()

  await chooseEmployees(dialog)
  await waitFor(() => expect(submitButton).toBeEnabled())
  change(dialog, '迟到宽限（分钟）', '')
  await waitFor(() => expect(dialog.getByText('请填写宽限分钟数。')).toBeVisible(), { timeout: 10000 })
  expect(submitButton).toBeDisabled()
  change(dialog, '迟到宽限（分钟）', '5.5')
  change(dialog, '早退宽限（分钟）', '1441')
  await waitFor(() => {
    const errors = dialog.getAllByText('请输入 0 至 1440 之间的整数。')
    expect(errors).toHaveLength(2)
    errors.forEach(error => expect(error).toBeVisible())
  }, { timeout: 10000 })
  expect(submitButton).toBeDisabled()
  submit()
  expect(api.post).not.toHaveBeenCalled()

  change(dialog, '迟到宽限（分钟）', String(draft.late_tolerance))
  expect(submitButton).toBeDisabled()
  change(dialog, '早退宽限（分钟）', String(draft.early_tolerance))
  await waitFor(() => expect(submitButton).toBeEnabled())
  submit()
  await dialog.findByText('当前日期已有宽限规则，请核对。')
  expect(api.post).toHaveBeenLastCalledWith(base, draft)
  expect(dialog.getByLabelText('规则名称')).toHaveValue(draft.name)
  expect(dialog.getByLabelText('排班结束日期')).toHaveValue(draft.end_date)
  expect(dialog.getByText('合成员工乙（E023）')).toBeInTheDocument()

  submit()
  expect(await screen.findByText('草稿已保存，可以另行启用。')).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(2)
  expect(api.post).toHaveBeenLastCalledWith(base, draft)
  expect(await screen.findByRole('row', { name: /节后班次宽限.*草稿/ })).toBeInTheDocument()
})

it('日期变化后重新选择员工，旧名单晚到也只能保存新日期的员工', async () => {
  const capture = vi.mocked(api.get).getMockImplementation()!
  const borrowed = { id: 41, employee_no: 'E041', name: '新日期借入员工' }
  const oldEnd = '2026-02-01'
  const pendingEnd = '2026-02-02'
  const newEnd = '2026-02-03'
  let finishPending!: (people: typeof staff) => void
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === eligible(draft.start_date, oldEnd)) return staff.slice(0, 1)
    if (path === eligible(draft.start_date, pendingEnd)) return new Promise(resolve => { finishPending = resolve })
    if (path === eligible(draft.start_date, newEnd)) return [borrowed]
    return capture(path)
  })
  const saved = { ...draft, end_date: newEnd, employee_ids: [borrowed.id], late_tolerance: 0, early_tolerance: 0 }
  vi.mocked(api.post).mockResolvedValue({ ...saved, id: 9, status: 'draft' })

  render(settings())
  await openTab()
  const dialog = await openDraft()
  change(dialog, '规则名称', saved.name)
  change(dialog, '排班开始日期', draft.start_date)
  change(dialog, '排班结束日期', oldEnd)
  await chooseEmployees(dialog, staff.slice(0, 1))
  expect(dialog.getByText('合成员工甲（E011）')).toBeInTheDocument()

  change(dialog, '排班结束日期', pendingEnd)
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(eligible(draft.start_date, pendingEnd)))
  expect(dialog.getByLabelText('适用员工')).toBeDisabled()
  expect(dialog.getByRole('button', { name: '保存草稿' })).toBeDisabled()
  expect(dialog.queryByText('合成员工甲（E011）')).not.toBeInTheDocument()

  change(dialog, '排班结束日期', newEnd)
  await waitFor(() => expect(dialog.getByLabelText('适用员工')).toBeEnabled())
  await act(async () => { finishPending(staff) })
  await openEmployeeOptions(dialog)
  expect(screen.queryByText('合成员工甲（E011）', { selector: '.ant-select-item-option-content' })).not.toBeInTheDocument()
  fireEvent.click(await screen.findByText('新日期借入员工（E041）', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(dialog.getByRole('button', { name: '保存草稿' }))
  await screen.findByText('草稿已保存，可以另行启用。')
  expect(api.post).toHaveBeenCalledWith(base, saved)
  expect(await screen.findByRole('row', { name: /新日期借入员工（E041）/ })).toBeInTheDocument()
})

it('按日期核对员工失败时停用选人和保存，重试仍保留日期和名称', async () => {
  const capture = vi.mocked(api.get).getMockImplementation()!
  const lookup = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(staff)
  vi.mocked(api.get).mockImplementation(async path => path === eligible(draft.start_date, draft.end_date) ? lookup() : capture(path))
  render(settings())
  await openTab()
  const dialog = await openDraft()
  change(dialog, '规则名称', draft.name)
  change(dialog, '排班开始日期', draft.start_date)
  change(dialog, '排班结束日期', draft.end_date)
  await dialog.findByText('员工名单加载失败，请重试。')
  expect(dialog.getByLabelText('适用员工')).toBeDisabled()
  expect(dialog.getByRole('button', { name: '保存草稿' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(dialog.getByRole('button', { name: '重新加载员工名单' }))
  await chooseEmployees(dialog)
  expect(lookup).toHaveBeenCalledTimes(2)
  expect(dialog.getByLabelText('规则名称')).toHaveValue(draft.name)
  expect(dialog.getByLabelText('排班结束日期')).toHaveValue(draft.end_date)
})

it('草稿另行启用，停用保留记录，启停失败时原因继续可编辑', async () => {
  vi.mocked(api.post).mockResolvedValueOnce({ ...rule, status: 'active' })
    .mockRejectedValueOnce(new ApiError(409, { code: 'CONFLICT', message: '此日期考勤已锁定，请由考勤管理员核对。' }))
    .mockResolvedValueOnce({ ...rule, status: 'inactive' })
  render(settings())
  await openTab()
  fireEvent.click(await screen.findByRole('button', { name: '启用规则' }))
  let dialog = within(await screen.findByRole('dialog'))
  const confirm = dialog.getByRole('button', { name: '确认启用' })
  expect(confirm).toBeEnabled()
  fireEvent.click(confirm)
  expect(await dialog.findByText('请填写操作原因。')).toBeVisible()
  expect(api.post).not.toHaveBeenCalled()
  change(dialog, '操作原因', '   ')
  fireEvent.click(confirm)
  expect(dialog.getByText('请填写操作原因。')).toBeVisible()
  expect(api.post).not.toHaveBeenCalled()
  change(dialog, '操作原因', ' 按确认后的考勤安排执行 ')
  fireEvent.click(confirm)
  await screen.findByText('已启用')
  expect(api.post).toHaveBeenLastCalledWith(`${base}/8/activate`, { reason: '按确认后的考勤安排执行' })
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

  fireEvent.click(screen.getByRole('button', { name: '停用规则' }))
  dialog = within(await screen.findByRole('dialog'))
  change(dialog, '操作原因', '适用安排已结束')
  fireEvent.click(dialog.getByRole('button', { name: '确认停用' }))
  await dialog.findByText('此日期考勤已锁定，请由考勤管理员核对。')
  expect(dialog.getByLabelText('操作原因')).toHaveValue('适用安排已结束')
  expect(screen.getByText('已启用')).toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: '确认停用' }))
  expect(await screen.findByText('已停用')).toBeInTheDocument()
  expect(api.post).toHaveBeenLastCalledWith(`${base}/8/deactivate`, { reason: '适用安排已结束' })
  expect(screen.getByText(draft.name)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '启用规则' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '停用规则' })).not.toBeInTheDocument()
})
