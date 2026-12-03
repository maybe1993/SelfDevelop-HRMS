import { renderAttendance as render } from './attendanceTestRender'
import { App } from 'antd'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { SchedulePeriodWarnings } from '../components/SchedulePeriodWarnings'
import { SchedulePeriodVersionPanel } from '../components/SchedulePeriodVersionPanel'
vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>()
  return { ...actual, api: { get: vi.fn(), post: vi.fn() } }
})
beforeEach(() => vi.resetAllMocks())
const row = { employee_id: 1, employee_name: '隔离员工', employee_no: 'E002', start_date: '2026-11-26', end_date: '2026-12-25', status: 'needs_review', known_hours: '0.00', threshold_hours: '48.00', missing_days: 1, issues: ['跨夜班归属未启用'], message: '暂不能确认是否超时', rule_name: '周期预警', rule_version: 1 }
it('已知零工时但跨夜无法核对时不显示未超标', async () => {
  vi.mocked(api.get).mockResolvedValue({ items: [row] })
  render(<SchedulePeriodWarnings start="2026-11-01" end="2026-11-30" refresh={0} />)
  expect(await screen.findByText('暂不能确认')).toBeInTheDocument()
  expect(screen.queryByText('未超标')).not.toBeInTheDocument()
  expect(screen.getByText('跨夜班归属未启用')).toBeInTheDocument()
  expect(screen.queryByText(/排班已经保留/)).not.toBeInTheDocument()
})
it('刷新读取失败后清除上次未超标结果', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ items: [{ ...row, status: 'ok' }] }).mockRejectedValueOnce(new Error('读取失败'))
  const r = render(<SchedulePeriodWarnings start="2026-11-01" end="2026-11-30" refresh={0} />)
  expect(await screen.findByText('未超标')).toBeInTheDocument()
  r.rerender(<SchedulePeriodWarnings start="2026-11-01" end="2026-11-30" refresh={1} />)
  await waitFor(() => expect(screen.getByText('本次预警读取失败，不能认定工时未超标')).toBeInTheDocument())
  expect(screen.queryByText('未超标')).not.toBeInTheDocument()
})
it('版本管理无权限时不宣称预警已经生效', async () => {
  vi.mocked(api.get).mockRejectedValue(new ApiError(404, { code: 'NOT_FOUND', message: '无权查看周期预警版本' }))
  render(<App><SchedulePeriodVersionPanel employees={[]} sources={[]} periods={[]} /></App>)
  expect(await screen.findByText('无权查看周期预警版本')).toBeInTheDocument()
  expect(screen.queryByText('已启用')).not.toBeInTheDocument()
})

it('旧方案显示只提醒，新方案可选择禁止保存', async () => {
  vi.mocked(api.get).mockResolvedValue([{ id: 1, name: '原方案', version: 1, employee_ids: [],
    start_date: '2026-12-07', end_date: '2026-12-13', state: 'enabled', event_id: 1, history: [] }])
  render(<App><SchedulePeriodVersionPanel employees={[]} sources={[]} periods={[]} /></App>)
  expect(await screen.findByText('只提醒')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '保存周期预警版本' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText('只提醒，允许保存')).toBeInTheDocument()
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '超过上限时' }))
  const choice = await screen.findByText('禁止保存', { selector: '.ant-select-item-option-content' })
  fireEvent.click(choice)
  expect(within(dialog).getByText('禁止保存', { selector: '.ant-select-selection-item' })).toBeInTheDocument()
})
