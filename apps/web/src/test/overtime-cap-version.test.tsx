import { renderAttendance as render } from './attendanceTestRender'
import { App } from 'antd'
import { fireEvent, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { OvertimeCapVersionPanel } from '../components/OvertimeCapVersionPanel'
vi.mock('../api/client', async (original) => ({ ...await original<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
const row = { id: 1, version: 1, name: '周期上限', period_name: '完整周期', ot_block_hours: '2', employee_ids: [2], start_date: '2026-11-01', end_date: '2026-11-30', state: 'preview_only', event_id: 0, history: [] }
const review = { review_digest: 'test', as_of: '2026-11-14', items: [{ employee_id: 2, employee_name: '演示员工', employee_no: 'E002', status: 'needs_review', known_minutes: 0, total_minutes: null, threshold_minutes: 120, issues: ['缺少日报，先核对'] }] }
const open = () => render(<App><OvertimeCapVersionPanel employees={[{ id: 2, name: '演示员工' }]} sources={[]} periods={[]} /></App>)
describe('周期加班上限须明确启用', () => {
  beforeEach(() => vi.resetAllMocks())
  it('未预览不能保存；说明只检查申请和最终批准，普通排班不拦', async () => {
    vi.mocked(api.get).mockResolvedValue([]); open()
    fireEvent.click(await screen.findByRole('button', { name: '核对并保存加班上限版本' }))
    expect(screen.getByRole('button', { name: '核对无误，保存上限版本' })).toBeDisabled()
    expect(screen.getByText(/普通排班不拦/)).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
  it('启用前先核对；资料不齐不能启用，不显示未超过', async () => {
    vi.mocked(api.get).mockResolvedValue([row]); vi.mocked(api.post).mockResolvedValue(review); open()
    fireEvent.click(await screen.findByRole('button', { name: '启用加班上限' }))
    fireEvent.change(screen.getByLabelText('加班上限操作原因'), { target: { value: '明确启用' } })
    expect(screen.getByRole('button', { name: '确认上限操作' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '重新核对启用依据' }))
    expect(await screen.findByText('资料待核对')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认上限操作' })).toBeDisabled()
    expect(screen.queryByText('当前已知未超过上限')).not.toBeInTheDocument()
  })
  it('错误后清除旧启用依据，资料损坏仍允许停止', async () => {
    vi.mocked(api.get).mockResolvedValue([{ ...row, state: 'enabled', event_id: 5, data_issue: '名单待核对' }]); vi.mocked(api.post).mockRejectedValue(new ApiError(409, { code: 'OVERTIME_CAP_VERSION_CHANGED', message: '启停状态已变化' })); open()
    fireEvent.click(await screen.findByRole('button', { name: '停止加班上限' }))
    fireEvent.change(screen.getByLabelText('加班上限操作原因'), { target: { value: '先停止核对' } })
    fireEvent.click(screen.getByRole('button', { name: '确认上限操作' }))
    expect(await screen.findByText('启停状态已变化')).toBeInTheDocument()
    expect(screen.queryByText('已停止')).not.toBeInTheDocument()
  })
})
