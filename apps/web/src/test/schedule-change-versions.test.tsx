import { App } from 'antd'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { scheduleApi } from '../api/schedule'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { ScheduleChangeVersionPanel } from '../components/ScheduleChangeVersionPanel'
import { SecondmentShiftRequests } from '../components/SecondmentShiftRequests'
import { attendanceTestWriter } from './attendanceTestRender'

vi.mock('../api/client', async (original) => {
  const actual = await original<typeof import('../api/client')>()
  return { ...actual, api: { get: vi.fn(), post: vi.fn() } }
})
const base = '/v1/attendance/settings/schedule-change-versions'
const sources = [
  { id: 3, name: '指定员工的排班审批', approval_enabled: true, status: 'active' },
  { id: 4, name: '只检查每周工时', approval_enabled: false, status: 'active' },
  { id: 5, name: '旧排班审批规则', approval_enabled: true, status: 'inactive' },
]
const employees = [{ id: 7, name: '员工甲' }, { id: 8, name: '员工乙' }]
const availableShifts = [
  { id: 10, code: 'D', name: '白班', standard_minutes: 480, crosses_midnight: false },
  { id: 11, code: 'N', name: '夜班', standard_minutes: 480, crosses_midnight: true },
]
const row = { id: 11, name: sources[0].name, version: 1, employee_ids: [7], start_date: '2027-01-04',
  end_date: '2027-01-10', state: 'preview_only', event_id: 0, history: [] }
const approvalManager = { ...attendanceTestWriter, permissions: [...attendanceTestWriter.permissions, 'attendance:schedule_approval_manage'] }
const open = (user = approvalManager) => render(<App><AttendanceAccessProvider user={user}>
  <ScheduleChangeVersionPanel sources={sources} employees={employees} candidatesReady />
</AttendanceAccessProvider></App>)
const select = async (label: string, name: string) => {
  fireEvent.mouseDown(screen.getByLabelText(label))
  fireEvent.click(await screen.findByText(name, { selector: '.ant-select-item-option-content' }))
}
beforeEach(() => { vi.restoreAllMocks(); vi.resetAllMocks() })

it.each([
  { label: '只读账号', user: { ...approvalManager, permissions: ['attendance:read', 'attendance:schedule_approval_manage'] } },
  { label: '只管本部门的管理员', user: { ...approvalManager, data_scope_unrestricted: false } },
  { label: '没有审批方案专权的全公司排班员', user: attendanceTestWriter },
])('$label不会加载审批方案或显示配置入口', ({ user }) => {
  open(user)
  expect(api.get).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: '新增排班审批方案' })).not.toBeInTheDocument()
})

it('仅从启用审批的有效规则创建方案，核对员工和日期并保留为待启用', async () => {
  const digest = 'a'.repeat(64)
  let created = false
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === base) return created ? [{ ...row, employee_choice_shift_ids: [11] }] : []
    if (path.endsWith('/employee-shift-options')) return availableShifts
    return { digest }
  })
  vi.mocked(api.post).mockImplementation(async () => { created = true })
  open()
  fireEvent.click(await screen.findByRole('button', { name: '新增排班审批方案' }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.mouseDown(screen.getByLabelText('排班规则'))
  expect(screen.queryByText('只检查每周工时')).not.toBeInTheDocument()
  expect(screen.queryByText('旧排班审批规则')).not.toBeInTheDocument()
  fireEvent.click(await screen.findByText(sources[0].name, { selector: '.ant-select-item-option-content' }))
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '保存方案' })).toBeEnabled(), { timeout: 15000 })
  expect(api.get).toHaveBeenCalledWith(base+'/sources/3')
  fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: row.start_date } })
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2027-01-03' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存方案' }))
  expect(await screen.findByText('请至少选择一名员工', {}, { timeout: 15000 })).toBeInTheDocument()
  expect(await screen.findByText('结束日期不能早于开始日期', {}, { timeout: 15000 })).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  await select('适用员工', '员工甲')
  await select('员工可选班次', '夜班（N）')
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: row.end_date } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存方案' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(base, {
    source_id: 3, employee_ids: [7], start_date: row.start_date, end_date: row.end_date,
    employee_choice_shift_ids: [11], expected_digest: digest,
  }))
  expect(await screen.findByText('待启用')).toBeInTheDocument()
  expect(screen.getByText('已指定 1 个')).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('规则暂时读取失败，须重新核对才能提交', async () => {
  let sourceReads = 0
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === base) return []
    if (path.endsWith('/employee-shift-options')) return availableShifts
    if (++sourceReads === 1) throw new Error('这条排班规则已变化')
    return { digest: 'b'.repeat(64) }
  })
  open()
  fireEvent.click(await screen.findByRole('button', { name: '新增排班审批方案' }))
  await select('排班规则', sources[0].name)
  expect(await screen.findByText('这条排班规则已变化')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '保存方案' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '重新核对规则' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '保存方案' })).toBeEnabled())
  expect(api.post).not.toHaveBeenCalled()
})

it('启用和停止都要说明原因，并按最新状态办理', async () => {
  let current = row
  vi.mocked(api.get).mockImplementation(async () => [current])
  vi.mocked(api.post).mockImplementation(async (_path, body) => {
    const action = (body as { action: string }).action
    current = { ...row, state: action, event_id: current.event_id + 1 }
  })
  open()
  for (const [index, action, button, why] of [
    [0, 'enabled', '启用审批方案', '一月调整班次先请主管核对'],
    [1, 'stopped', '停止审批方案', '本次排班调整已结束'],
  ] as const) {
    fireEvent.click(await screen.findByRole('button', { name: button }))
    const confirm = within(await screen.findByRole('dialog')).getByRole('button', { name: '确认操作' })
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: '操作原因' }), { target: { value: why } })
    fireEvent.click(confirm)
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(base+'/11/action', {
      expected_event_id: index, action, reason: why,
    }))
  }
  expect(await screen.findByText('已停止')).toBeInTheDocument()
})

it('状态已被别人修改时显示原因并读取当前方案', async () => {
  vi.mocked(api.get).mockResolvedValueOnce([row]).mockResolvedValueOnce([{ ...row, state: 'enabled', event_id: 1 }])
  vi.mocked(api.post).mockRejectedValue(new Error('另一位管理员刚启用了这份方案，请重新核对。'))
  open()
  fireEvent.click(await screen.findByRole('button', { name: '启用审批方案' }))
  fireEvent.change(screen.getByLabelText('操作原因'), { target: { value: '一月开始审批' } })
  fireEvent.click(screen.getByRole('button', { name: '确认操作' }))
  expect(await screen.findByText('另一位管理员刚启用了这份方案，请重新核对。')).toBeInTheDocument()
  expect(await screen.findByRole('button', { name: '停止审批方案' })).toBeInTheDocument()
})

it('借调员工的调班弹窗只显示当天可以选择的班次', async () => {
  vi.spyOn(scheduleApi, 'ownSecondmentSchedule').mockResolvedValue({ shifts: availableShifts, rows: [
    { employee_id: 7, work_date: '2027-01-04', shift_id: 8, shift_code: 'O', shift_name: '原班次', source: 'manual', employee_choice_shift_ids: [10] },
    { employee_id: 7, work_date: '2027-01-05', shift_id: 8, shift_code: 'O', shift_name: '原班次', source: 'manual', employee_choice_shift_ids: [11] },
  ] })
  render(<App><SecondmentShiftRequests period="2027-01" onSaved={vi.fn()} /></App>)
  const day = await screen.findByRole('row', { name: /2027-01-04/ })
  fireEvent.click(within(day).getByRole('button', { name: '申请调班' }))
  await screen.findByRole('dialog')
  fireEvent.mouseDown(screen.getByLabelText('申请班次'))
  expect(await screen.findByText('白班（D）', { selector: '.ant-select-item-option-content' })).toBeInTheDocument()
  expect(screen.queryByText('夜班（N）')).not.toBeInTheDocument()
})
