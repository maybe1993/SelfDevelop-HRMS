import { renderAttendance as render } from './attendanceTestRender'
import { App } from 'antd'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { ScheduleCalendarVersionPanel } from '../components/ScheduleCalendarVersionPanel'
vi.mock('../api/client', async (original) => ({ ...await original<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
const row = { id: 1, name: '日历限制', calendar_name: '标准日历', version: 1, employee_ids: [2], start_date: '2026-11-13', end_date: '2026-11-16', state: 'enabled', event_id: 3, history: [] }
const open = () => render(<App><ScheduleCalendarVersionPanel employees={[{ id: 2, name: '演示员工' }]} sources={[]} calendars={[]} /></App>)
describe('日历限制版本', () => {
  beforeEach(() => vi.resetAllMocks())
  it('依据变化允许停止并保留状态，失败时不宣称成功', async () => {
    vi.mocked(api.get).mockResolvedValue([{ ...row, basis_issue: '日历依据已变化，请HR重新核对' }])
    vi.mocked(api.post).mockRejectedValue(new Error('日期已锁定，请先核对'))
    open()
    fireEvent.click(await screen.findByRole('button', { name: '停止日历限制' }))
    fireEvent.change(screen.getByLabelText('日历限制操作原因'), { target: { value: '重新核对' } })
    fireEvent.click(screen.getByRole('button', { name: '确认操作' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/calendar-restriction-versions/1/action', { expected_event_id: 3, action: 'stopped', reason: '重新核对' }))
    expect(await screen.findByText('日期已锁定，请先核对')).toBeInTheDocument()
    expect(screen.getByText('已启用·依据待核对')).toBeInTheDocument()
  })
  it('已停止且依据变化的版本不可直接启用', async () => {
    vi.mocked(api.get).mockResolvedValue([{ ...row, state: 'stopped', basis_issue: '依据待核对' }])
    open()
    expect(await screen.findByRole('button', { name: '启用日历限制' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '查看逐日依据' })).toBeEnabled()
  })
  it('读取失败显示错误，不宣称已启用', async () => {
    vi.mocked(api.get).mockRejectedValue(new ApiError(403, { code: 'FORBIDDEN', message: '无权查看日历限制版本' }))
    open()
    expect(await screen.findByText('无权查看日历限制版本')).toBeInTheDocument()
    expect(screen.queryByText('已启用')).not.toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
  it('保存前必须先生成逐日预览，方向明确为禁止工作班', async () => {
    vi.mocked(api.get).mockResolvedValue([])
    open()
    fireEvent.click(screen.getByRole('button', { name: '核对并保存日历限制版本' }))
    expect(await screen.findByRole('button', { name: '核对无误，保存版本' })).toBeDisabled()
    expect(screen.getByText('日历休息日、节假日禁止排工作班')).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
  it('查看保存依据显示日期来源和限制，不能替代当前启用状态', async () => {
    vi.mocked(api.get).mockImplementation(async (url) => url.endsWith('/preview') ? { days: [{ date: '2026-11-14', kind: 'rest', source: 'special', restricted: true }] } : [row])
    open()
    fireEvent.click(await screen.findByRole('button', { name: '查看逐日依据' }))
    expect(await screen.findByText('日历特殊日期')).toBeInTheDocument()
    expect(screen.getByText('禁止排工作班；可排休息班')).toBeInTheDocument()
    expect(screen.getByText('已启用')).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
  it('条件限制明确说明已批准加班，不把所有休息日都显示为无条件禁止工作班', async () => {
    vi.mocked(api.get).mockImplementation(async (url) => url.endsWith('/preview') ? { days: [{ date: '2026-11-14', kind: 'rest', source: 'weekly', restricted: false, overtime_rest_only: true }] } : [row])
    open()
    fireEvent.click(await screen.findByRole('button', { name: '查看逐日依据' }))
    expect(await screen.findByText('有已批准加班时只能排休息班')).toBeInTheDocument()
    expect(screen.queryByText('禁止排工作班；可排休息班')).not.toBeInTheDocument()
  })

})
