import { renderAttendance as render } from './attendanceTestRender'
// 预览不写考勤；本组明确使用全公司经办角色，权限反例另测。
import { App } from 'antd'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { OvertimeCapPreviewPanel } from '../components/OvertimeCapPreviewPanel'
vi.mock('../api/client', async (original) => ({ ...await original<typeof import('../api/client')>(), api: { post: vi.fn() } }))
const data = { preview_only: true, as_of: '2026-11-13T12:00:00+08:00', period_name: '完整周期', source_name: '上限来源', input_digest: 'test', message: '只读预览', items: [{ employee_id: 2, employee_name: '演示员工', employee_no: 'E002', status: 'needs_review', actual_minutes: 0, application_minutes: 120, overlap_minutes: 0, known_minutes: 120, total_minutes: null, threshold_minutes: 120, known_exceeded: false, issues: ['缺少日报，不能把实际加班当作0'], days: [] }] }
async function open() {
  render(<App><OvertimeCapPreviewPanel employees={[{ id: 2, name: '演示员工' }]} sources={[{ id: 1, name: '上限来源', ot_block_hours: 2 }]} periods={[{ id: 3, name: '完整周期', status: 'active' }]} /></App>)
  fireEvent.click(screen.getByRole('button', { name: '核对周期加班上限' }))
  for (const [label, text] of [['上限来源', '上限来源'], ['明确使用的考勤周期', '完整周期'], ['员工', '演示员工']]) {
    fireEvent.mouseDown(screen.getByLabelText(label))
    fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' }))
  }
  fireEvent.change(screen.getByLabelText('完整周期开始日期'), { target: { value: '2026-11-01' } })
  fireEvent.change(screen.getByLabelText('完整周期结束日期'), { target: { value: '2026-11-30' } })
}
describe('周期加班上限只读预览', () => {
  beforeEach(() => vi.resetAllMocks())
  it('资料不齐显示待核对，不宣称未超过；改变日期清除旧结果', async () => {
    vi.mocked(api.post).mockResolvedValue(data)
    await open(); fireEvent.click(screen.getByRole('button', { name: '生成核对预览' }))
    expect(await screen.findByText('资料待核对')).toBeInTheDocument()
    expect(screen.getByText('至少 120，待核对')).toBeInTheDocument()
    expect(screen.queryByText('当前已知加班未超过上限')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '启用' })).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('完整周期结束日期'), { target: { value: '2026-12-01' } })
    expect(screen.queryByText('资料待核对')).not.toBeInTheDocument()
  })
  it('读取失败清除上次预览并显示错误', async () => {
    vi.mocked(api.post).mockResolvedValueOnce(data).mockRejectedValueOnce(new Error('周期无法核对'))
    await open(); fireEvent.click(screen.getByRole('button', { name: '生成核对预览' }))
    expect(await screen.findByText('资料待核对')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '生成核对预览' }))
    await waitFor(() => expect(screen.queryByText('资料待核对')).not.toBeInTheDocument())
    expect(await screen.findAllByText('周期无法核对')).not.toHaveLength(0)
  })
  it('等于上限只显示当前已知未超过，不预测全周期', async () => {
    vi.mocked(api.post).mockResolvedValue({ ...data, items: [{ ...data.items[0], status: 'within_preview', total_minutes: 120, issues: [] }] })
    await open(); fireEvent.click(screen.getByRole('button', { name: '生成核对预览' }))
    expect(await screen.findByText('当前已知加班未超过上限')).toBeInTheDocument()
    expect(screen.queryByText('当前已知加班超过上限')).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/overtime-cap-preview', { source_id: 1, period_id: 3, employee_ids: [2], start_date: '2026-11-01', end_date: '2026-11-30' })
  })
})
