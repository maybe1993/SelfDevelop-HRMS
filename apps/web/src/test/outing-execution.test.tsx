import { renderAttendance as render } from './attendanceTestRender'
import { App } from 'antd'
import { screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import { beforeEach, afterEach, describe, it, expect, vi } from 'vitest'
import { OutingExecutionPanel } from '../components/OutingExecutionPanel'
import { api, ApiError } from '../api/client'
vi.mock('../api/client', async () => ({ ...await vi.importActual<typeof import('../api/client')>('../api/client'), api: { get: vi.fn(), post: vi.fn() } }))
const props = { employees: [{ id: 2, name: '演示员工' }], candidatesReady: true }
const row = { id: 8, name: '演示单列方案', rule_version_id: 5, day_version_id: 7, day_event_id: 11, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02', digest: 'c'.repeat(64), state: 'draft', message: '仅保存，未计时', last_event_id: 0, events: [] }
const reviews = [{ id: 5, version: 2, state: 'review_only', digest: 'a'.repeat(64), snapshot: { name: '无需打卡外出', kind: 'outing', punch_required: false, count_rest_days: false, min_minutes: 30, step_minutes: 15, max_minutes: 100 } }, { id: 6, version: 1, state: 'review_only', digest: 'd'.repeat(64), snapshot: { name: '需打卡不能启用', kind: 'outing', punch_required: true, count_rest_days: false } }]
const plans = [{ id: 7, version: 1, digest: 'b'.repeat(64), event_id: 11, state: 'enabled', snapshot: { name: '明确外出归属', scenario: 'outing', method: 'schedule_day' } }]
beforeEach(() => { vi.mocked(api.get).mockImplementation(async path => path.includes('public-outing-rule-versions') ? reviews : path.includes('day-policies') ? plans : [row]); vi.mocked(api.post).mockResolvedValue(row) })
afterEach(() => { cleanup(); vi.resetAllMocks() })
describe('外出单列分钟', () => {
 it('名单不完整不能保存，加载失败不保留部分候选', async () => {
  vi.mocked(api.get).mockRejectedValue(new ApiError(503, { code: 'UNAVAILABLE', message: '计时方案读取失败' }))
  render(<App><OutingExecutionPanel {...props} candidatesReady={false} /></App>)
  expect(screen.getByRole('button', { name: '保存外出计时方案' })).toBeDisabled()
  expect(await screen.findByText('计时方案读取失败')).toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
 })
 it('明确选版与范围保存，不自动启用或重算', async () => {
  render(<App><OutingExecutionPanel {...props} /></App>); await waitFor(() => expect(screen.getByRole('button', { name: '保存外出计时方案' })).toBeEnabled()); fireEvent.click(screen.getByRole('button', { name: '保存外出计时方案' }))
  expect(api.post).not.toHaveBeenCalled(); fireEvent.change(screen.getByLabelText('计时方案名称'), { target: { value: '明确单列' } })
  for (const [label, option] of [['明确外出规则存档', '无需打卡外出 · 核对第2版（编号5）'], ['明确已启用的外出排班日归属', '明确外出归属 · 第1版（编号7）'], ['选择员工', '演示员工']]) {
   fireEvent.mouseDown(screen.getByLabelText(label)); fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
  }
  fireEvent.change(screen.getByLabelText('排班开始日期'), { target: { value: '2026-11-02' } }); fireEvent.change(screen.getByLabelText('排班结束日期（最多31天）'), { target: { value: '2026-11-02' } })
  fireEvent.click(screen.getByRole('button', { name: '保存未启用方案' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/outing-execution', { name: '明确单列', replaces_id: null, rule_version_id: 5, expected_rule_digest: 'a'.repeat(64), day_version_id: 7, expected_day_digest: 'b'.repeat(64), day_event_id: 11, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02' }))
  expect(api.post).toHaveBeenCalledTimes(1)
 })
 it('启用须填写原因，并提示旧单列方案限制和重算入口', async () => {
  render(<App><OutingExecutionPanel {...props} /></App>)
  expect(screen.getByText(/同一员工同一天的外出与出差旧单列方案不能同时启用。即使其中一项已暂停，也不能启用另一项。/)).toBeInTheDocument()
  expect(screen.getByText(/如需同时把外出和出差计入出勤，请使用下方的「公出计入出勤」，重叠时段只计算一次。/)).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: '启用单列分钟' }))
  await screen.findByLabelText('操作原因'); fireEvent.click(screen.getByRole('button', { name: '确认保存启停记录' })); await screen.findByText('请填写操作原因后再保存', {}, { timeout: 10000 }); expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('操作原因'), { target: { value: '核对后启用' } }); fireEvent.click(screen.getByRole('button', { name: '确认保存启停记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/outing-execution/8/actions', { checksum: row.digest, expected_event_id: 0, action: 'enabled', reason: '核对后启用' }))
  expect(await screen.findByText('启停记录已保存。请到「考勤工作台」选择相关月份，点击「重新计算」，再到「考勤日报」查看。')).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
 })
 it('被接替的版本只可查看，历史原因可回读', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('public-outing-rule-versions') ? reviews : path.includes('day-policies') ? plans : [{ ...row, state: 'replaced', last_event_id: 18, events: [{ id: 18, action: 'stopped', reason: '原方案核对后暂停', actor_id: 1, created_at: '2026-11-21T10:00:00Z' }] }])
  render(<App><OutingExecutionPanel {...props} /></App>); fireEvent.click(await screen.findByRole('button', { name: '查看方案与历史' })); expect(await screen.findByText('原方案核对后暂停')).toBeInTheDocument(); expect(screen.queryByRole('button', { name: '恢复启用' })).not.toBeInTheDocument()
 })
})
