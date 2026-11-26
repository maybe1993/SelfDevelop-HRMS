import { renderAttendance as render } from './attendanceTestRender'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { DayOwnershipPanel } from '../components/DayOwnershipPanel'
import { api } from '../api/client'
vi.mock('../api/client', () => ({ api: { get: vi.fn(), post: vi.fn() } }))
const scenes = [
  { key: 'overtime_approval', name: '审批加班', methods: ['start_day', 'natural_split'], detail: '首批开始日', consumer_supported: true, supported_methods: ['start_day'] },
  { key: 'business_day', name: '业务日划分', methods: ['natural_day'], detail: '按自然日划分', consumer_supported: false, supported_methods: [] },
]
const snapshot = { name: '合成跨日方案', scenario: 'overtime_approval', method: 'start_day', scope_type: 'employee', scope_values: [7] }
const row = { id: 3, plan_id: 2, version: 1, snapshot, effective_from: '2026-11-03', effective_to: '2026-11-30', digest: 'a'.repeat(64), state: 'preview_only', event_id: 0, consumer_supported: true }
function open() { render(<App><DayOwnershipPanel employees={[{ id: 7, name: '合成人员' }]} positions={[]} departments={[]} /></App>) }
beforeEach(() => vi.clearAllMocks())
it('只读目录不请求管理资料，不把尚未接入场景显示为生效', async () => {
  vi.mocked(api.get).mockResolvedValue({ scenes, can_manage: false, can_publish: false })
  open()
  expect(await screen.findByText('业务日划分')).toBeInTheDocument()
  expect(screen.getByText('仅保存方案，未接入计算')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增归属方案' })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledTimes(1)
})
it('未支持的版本无法启用；已支持版本必须明确确认', async () => {
  vi.mocked(api.get).mockImplementation(async url => url.endsWith('/catalog') ? { scenes, can_manage: true, can_publish: true } : [row, { ...row, id: 4, snapshot: { ...snapshot, name: '日切草案', scenario: 'business_day', method: 'natural_day' }, consumer_supported: false }])
  vi.mocked(api.post).mockResolvedValue({})
  open()
  const buttons = await screen.findAllByRole('button', { name: '用于重算' })
  expect(buttons[1]).toBeDisabled()
  fireEvent.click(buttons[0]);expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(await screen.findByRole('button', { name: '确认用于重算' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/day-policies/3/enabled', { expected_digest: row.digest, expected_event_id: 0 }))
}, 30000)
it('后一次核对失败时清除前次命中结果', async () => {
  vi.mocked(api.get).mockImplementation(async url => url.endsWith('/catalog') ? { scenes, can_manage: true, can_publish: true } : [])
  vi.mocked(api.post).mockResolvedValueOnce({ selected: row, reason: '仅核对归属方案' }).mockRejectedValueOnce(new Error('范围冲突'))
  open()
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '核对员工' }))
  fireEvent.click(await screen.findByText('合成人员'))
  fireEvent.click(screen.getByRole('button', { name: '核对选用方案' }))
  expect(await screen.findByText(/合成跨日方案，版本1/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '核对选用方案' }))
  await waitFor(() => expect(screen.queryByText(/合成跨日方案，版本1/)).not.toBeInTheDocument())
  expect(await screen.findByText('范围冲突')).toBeInTheDocument()
}, 30000)

it('打卡归属确认说明实际核对内容，保存状态不直接改日报', async () => {
  const punchScene = { key: 'punch', name: '打卡与配班', methods: ['provided_work_date', 'by_schedule'], detail: '按明确考勤日核对', consumer_supported: true, supported_methods: ['provided_work_date'] }
  vi.mocked(api.get).mockImplementation(async url => url.endsWith('/catalog') ? { scenes: [...scenes, punchScene], can_manage: true, can_publish: true } : [{ ...row, snapshot: { ...snapshot, scenario: 'punch', method: 'provided_work_date' } }])
  vi.mocked(api.post).mockResolvedValue({})
  open()
  fireEvent.click(await screen.findByRole('button', { name: '用于重算' }))
  expect(screen.getByText(/打卡方案另查跨日卡片冲突，原始卡保留/)).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(await screen.findByRole('button', { name: '确认用于重算' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/day-policies/3/enabled', { expected_digest: row.digest, expected_event_id: 0 }))
}, 30000)
