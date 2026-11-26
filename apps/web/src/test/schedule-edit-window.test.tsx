import { renderAttendance as render } from './attendanceTestRender'
import { App } from 'antd'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { ScheduleEditWindowPanel } from '../components/ScheduleEditWindowPanel'
vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>()
  return { ...actual, api: { get: vi.fn(), post: vi.fn() } }
})
const row = { edit_window: 'this_month', id: 1, name: '本月期限', version: 1, employee_ids: [2], start_date: '2026-11-09', end_date: '2026-11-10', state: 'enabled', event_id: 3, history: [] }
const open = () => render(<App><ScheduleEditWindowPanel employees={[{ id: 2, name: '演示员工' }]} sources={[]} /></App>)
describe('排班修改期限版本', () => {
  beforeEach(() => vi.resetAllMocks())
  it('停止被拒绝时保留已启用状态，使用当前操作编号', async () => {
    vi.mocked(api.get).mockResolvedValue([row])
    vi.mocked(api.post).mockRejectedValue(new Error('该日期已锁定，请先由 HR 核对'))
    open()
    fireEvent.click(await screen.findByRole('button', { name: '停止期限' }))
    fireEvent.change(screen.getByLabelText('操作原因'), { target: { value: '隔离核对停止' } })
    fireEvent.click(screen.getByRole('button', { name: '确认操作' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/edit-window-versions/1/action', { expected_event_id: 3, action: 'stopped', reason: '隔离核对停止' }))
    expect(await screen.findByText('该日期已锁定，请先由 HR 核对')).toBeInTheDocument()
    expect(screen.getByText('已启用')).toBeInTheDocument()
    expect(screen.getByText('本月及以后')).toBeInTheDocument()
  })
  it('读取失败明确显示错误，不宣称已启用检查', async () => {
    vi.mocked(api.get).mockRejectedValue(new ApiError(404, { code: 'NOT_FOUND', message: '无权查看检查版本' }))
    open()
    expect(await screen.findByText('无权查看检查版本')).toBeInTheDocument()
    expect(screen.queryByText('已启用')).not.toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('损坏版本明确标为待核对，不提供直接启停操作', async () => {
  vi.mocked(api.get).mockResolvedValue([{ ...row, employee_ids: [], data_issue: '排班期限版本的员工名单无法核对，请联系管理员核对版本资料' }])
  open()
  expect(await screen.findByText('资料待核对')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '停止期限' })).toBeDisabled()
  expect(screen.queryByText('已启用')).not.toBeInTheDocument()
})

  it('提前零天与每月截止日显示明确边界，不隐去零值', async () => {
    vi.mocked(api.get).mockResolvedValue([{ ...row, edit_window: 'next_n_days', edit_window_days: 0 }, { ...row, id: 2, edit_window: 'day_of_month', edit_window_days: 31 }])
    open()
    expect(await screen.findByText('今天＋0天及以后')).toBeInTheDocument()
    expect(await screen.findByText('每月31日截止（含当天，短月取月末）')).toBeInTheDocument()
  })

})
