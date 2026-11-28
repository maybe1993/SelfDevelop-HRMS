import { App } from 'antd'
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react'
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { PublicAttendancePanel } from '../components/PublicAttendancePanel'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { attendanceTestWriter } from './attendanceTestRender'
import { api, ApiError, type CurrentUser } from '../api/client'

vi.mock('../api/client', async () => ({ ...await vi.importActual<typeof import('../api/client')>('../api/client'), api: { get: vi.fn(), post: vi.fn() } }))
const base = '/v1/attendance/public-attendance'
const props = { employees: [{ id: 2, name: '合成员工' }], candidatesReady: true }
const row = { id: 8, name: '合成公出出勤', outing_rule_id: 5, outing_day_id: 7, trip_rule_id: 6, trip_day_id: 9, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02', digest: 'c'.repeat(64), state: 'draft', message: '仅保存', last_event_id: 0, events: [] }
const reviews = [{ id: 5, version: 2, state: 'review_only', digest: 'a'.repeat(64), snapshot: { name: '合成外出', kind: 'outing', punch_required: false } }, { id: 6, version: 1, state: 'review_only', digest: 'd'.repeat(64), snapshot: { name: '合成出差', kind: 'trip', punch_required: true } }]
const plans = [{ id: 7, version: 1, digest: 'b'.repeat(64), event_id: 11, state: 'enabled', snapshot: { name: '外出归属', scenario: 'outing', method: 'schedule_day' } }, { id: 9, version: 1, digest: 'e'.repeat(64), event_id: 12, state: 'enabled', snapshot: { name: '出差归属', scenario: 'business_trip', method: 'schedule_day' } }]
function ui(user: CurrentUser | null = attendanceTestWriter, ready = true) {
  return <App><AttendanceAccessProvider user={user}><PublicAttendancePanel {...props} candidatesReady={ready} /></AttendanceAccessProvider></App>
}
beforeEach(() => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('rule-versions') ? reviews : path.includes('day-policies') ? plans : [row])
  vi.mocked(api.post).mockResolvedValue(row)
})
afterEach(() => { cleanup(); vi.resetAllMocks() })
async function open() {
  await waitFor(() => expect(screen.getByRole('button', { name: '保存公出出勤方案' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: '保存公出出勤方案' }))
  return screen.findByRole('dialog', { name: '保存公出出勤方案' })
}
async function choose(label: string, value: string) {
  fireEvent.mouseDown(screen.getByLabelText(label))
  fireEvent.click(await screen.findByText(value, { selector: '.ant-select-item-option-content' }))
}
it('无账号和只读角色不读取方案、不开放入口', () => {
  const r = render(ui(null))
  expect(screen.queryByRole('button', { name: '保存公出出勤方案' })).not.toBeInTheDocument()
  r.rerender(ui({ ...attendanceTestWriter, permissions: ['attendance:read'] }))
  expect(api.get).not.toHaveBeenCalled(); expect(api.post).not.toHaveBeenCalled()
})
it('维护角色可保存，缺少重算权限不能启停', async () => {
  render(ui({ ...attendanceTestWriter, permissions: ['attendance:write'] }))
  await open(); expect(screen.queryByRole('button', { name: '启用' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('读取失败清空名单和表格，保存禁用；明确重试可恢复', async () => {
  vi.mocked(api.get).mockRejectedValue(new ApiError(503, { code: 'UNAVAILABLE', message: '公出方案暂时无法读取' }))
  render(ui()); expect(await screen.findByText('公出方案暂时无法读取')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '保存公出出勤方案' })).toBeDisabled()
  vi.mocked(api.get).mockImplementation(async path => path.includes('rule-versions') ? reviews : path.includes('day-policies') ? plans : [row])
  fireEvent.click(screen.getByRole('button', { name: '重新加载公出出勤方案' })); await open()
})
it('外出和出差可同单选用，各自绑定归属；仅保存不启用或重算', async () => {
  render(ui()); const dialog = await open()
  fireEvent.change(screen.getByLabelText('方案名称'), { target: { value: '明确两种公出' } })
  await choose('计入出勤的公出类型', '外出'); await choose('计入出勤的公出类型', '出差')
  await choose('外出核对版本', '合成外出 · 核对第2版（无需打卡）')
  await choose('外出已启用的排班日归属', '外出归属 · 第1版')
  await choose('出差核对版本', '合成出差 · 核对第1版（需要打卡）')
  await choose('出差已启用的排班日归属', '出差归属 · 第1版')
  await choose('选择员工', '合成员工')
  for (const label of ['排班开始日期', '排班结束日期（最多31天）']) fireEvent.change(screen.getByLabelText(label), { target: { value: '2026-11-02' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '仅保存方案' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(base, {
    name: '明确两种公出', replaces_id: null, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02',
    outing: { rule_id: 5, expected_rule_digest: 'a'.repeat(64), day_id: 7, expected_day_digest: 'b'.repeat(64), event_id: 11 },
    trip: { rule_id: 6, expected_rule_digest: 'd'.repeat(64), day_id: 9, expected_day_digest: 'e'.repeat(64), event_id: 12 },
  })); expect(api.post).toHaveBeenCalledTimes(1)
})
it('启用必须填原因，提交原状态编号；没有自动重算', async () => {
  render(ui()); fireEvent.click(await screen.findByRole('button', { name: '启用' }))
  await screen.findByLabelText('操作原因')
  fireEvent.click(screen.getByRole('button', { name: '确认保存启停记录' }))
  await screen.findByText('请填写操作原因后再保存', {}, { timeout: 10000 }); expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('操作原因'), { target: { value: '核对后启用' } })
  fireEvent.click(screen.getByRole('button', { name: '确认保存启停记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(base + '/8/actions', { checksum: row.digest, expected_event_id: 0, action: 'enabled', reason: '核对后启用' }))
  expect(api.post).toHaveBeenCalledTimes(1)
})
it('锁定或来源变化拒绝启用时，保留失败说明', async () => {
  vi.mocked(api.post).mockRejectedValue(new ApiError(409, { code: 'LOCKED', message: '考勤期间已锁定，本次未保存' }))
  render(ui()); fireEvent.click(await screen.findByRole('button', { name: '启用' }))
  fireEvent.change(screen.getByLabelText('操作原因'), { target: { value: '核对' } })
  fireEvent.click(screen.getByRole('button', { name: '确认保存启停记录' }))
  expect(await screen.findByText('考勤期间已锁定，本次未保存')).toBeInTheDocument()
  expect(screen.getByRole('dialog')).toBeInTheDocument()
})
it('收回权限后关闭原表单和确认，不保留原账号选择', async () => {
  const r = render(ui()); await open()
  fireEvent.change(screen.getByLabelText('方案名称'), { target: { value: '旧账号内容' } })
  r.rerender(ui({ ...attendanceTestWriter, permissions: ['attendance:read'] }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  r.rerender(ui()); await open(); expect(screen.getByLabelText('方案名称')).toHaveValue('')
  expect(api.post).not.toHaveBeenCalled()
})
it('员工名单不完整时关闭旧选择并停止保存', async () => {
  const r = render(ui()); await open()
  r.rerender(ui(attendanceTestWriter, false))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByRole('button', { name: '保存公出出勤方案' })).toBeDisabled(); expect(api.post).not.toHaveBeenCalled()
})
