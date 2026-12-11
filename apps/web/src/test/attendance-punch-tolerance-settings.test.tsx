import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError, api } from '../api/client'
import AttendanceSettingsPage from '../pages/AttendanceSettingsPage'
import { attendanceTestWriter } from './attendanceTestRender'

const base = '/v1/attendance/settings/punch-tolerances'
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

async function chooseEmployees(dialog: ReturnType<typeof within>) {
  fireEvent.mouseDown(dialog.getByLabelText('适用员工'))
  for (const person of staff) {
    fireEvent.click(await screen.findByText(`${person.name}（${person.employee_no}）`, { selector: '.ant-select-item-option-content' }))
  }
}

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === base) return [rule]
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
  vi.mocked(api.get).mockImplementation(async path => path.startsWith('/v1/staff-options/attendance?')
    ? { total: staff.length, items: staff } : path.endsWith('/capabilities') ? { version: 1, items: [] } : [])
  vi.mocked(api.post)
    .mockRejectedValueOnce(new ApiError(409, { code: 'CONFLICT', message: '当前日期已有宽限规则，请核对。' }))
    .mockResolvedValueOnce(rule)
  render(settings())
  await openTab()
  const dialog = await openDraft()
  change(dialog, '规则名称', draft.name)
  change(dialog, '排班开始日期', draft.start_date)
  change(dialog, '排班结束日期', '2027-01-02')
  change(dialog, '迟到宽限（分钟）', '5.5')
  change(dialog, '早退宽限（分钟）', '1441')
  const submit = () => fireEvent.click(dialog.getByRole('button', { name: '保存草稿' }))
  submit()
  await dialog.findByText('请至少选择一名员工。')
  expect(dialog.getByText('适用排班日期最多 366 天。')).toBeInTheDocument()
  expect(dialog.getAllByText('请输入 0 至 1440 之间的整数。')).toHaveLength(2)
  expect(api.post).not.toHaveBeenCalled()

  await chooseEmployees(dialog)
  change(dialog, '排班结束日期', draft.end_date)
  change(dialog, '迟到宽限（分钟）', String(draft.late_tolerance))
  change(dialog, '早退宽限（分钟）', String(draft.early_tolerance))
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

it('草稿另行启用，停用保留记录，启停失败时原因继续可编辑', async () => {
  vi.mocked(api.post).mockResolvedValueOnce({ ...rule, status: 'active' })
    .mockRejectedValueOnce(new ApiError(409, { code: 'CONFLICT', message: '此日期考勤已锁定，请由考勤管理员核对。' }))
    .mockResolvedValueOnce({ ...rule, status: 'inactive' })
  render(settings())
  await openTab()
  fireEvent.click(await screen.findByRole('button', { name: '启用规则' }))
  let dialog = within(await screen.findByRole('dialog'))
  fireEvent.click(dialog.getByRole('button', { name: '确认启用' }))
  await dialog.findByText('请填写操作原因。')
  expect(api.post).not.toHaveBeenCalled()
  change(dialog, '操作原因', ' 按确认后的考勤安排执行 ')
  fireEvent.click(dialog.getByRole('button', { name: '确认启用' }))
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
