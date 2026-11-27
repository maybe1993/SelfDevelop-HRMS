import { renderAttendance as render } from './attendanceTestRender'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { api, ApiError } from '../api/client'
import { PublicOutingRuleVersionsPanel } from '../components/PublicOutingRuleVersionsPanel'
vi.mock('../api/client', async original => ({ ...await original<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
const base = '/v1/attendance/public-outing-rule-versions'
const snapshot = { id: 1, name: '原外出规则', kind: 'outing', scope_type: 'all', scope_values: null, status: 'active', min_minutes: 30, step_minutes: 15, max_minutes: 480, punch_required: true, count_rest_days: false }
const row = { id: 1, source_id: 1, version: 1, snapshot, snapshot_verified: true, employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30', created_by: 1, created_at: '2026-11-20T08:00:00Z', state: 'needs_review', message: '原规则已变化，原保存内容保留' }
const props = { employees: [{ id: 2, name: '合成员工' }], candidatesReady: true, sources: [{ id: 1, name: '原外出规则', status: 'active' }, { id: 2, name: '另一规则', status: 'active' }] }
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.get).mockImplementation(async path => path === base ? [] : { snapshot, digest: 'a'.repeat(64) }); vi.mocked(api.post).mockResolvedValue({ idempotent: false }) })
async function pick(label: string, text: string) { fireEvent.mouseDown(screen.getByLabelText(label)); fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' })) }
async function form() {
 render(<App><PublicOutingRuleVersionsPanel {...props} /></App>); fireEvent.click(screen.getByRole('button', { name: '保存公出规则存档' }))
 await pick('原公出规则', '原外出规则'); await pick('选择员工', '合成员工')
 fireEvent.change(screen.getByLabelText('适用开始日期'), { target: { value: '2026-11-01' } }); fireEvent.change(screen.getByLabelText('适用结束日期'), { target: { value: '2026-11-30' } })
 expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
 fireEvent.click(screen.getByRole('button', { name: '读取原规则参数' })); await screen.findByText('原外出规则（编号 1）')
}
it('必须先展示原参数，保存携带所读摘要，不悄悄重新取新参数', async () => {
 await form(); fireEvent.click(screen.getByRole('button', { name: '保存规则存档' }))
 await waitFor(() => expect(api.post).toHaveBeenCalledWith(base, { source_id: 1, employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30', expected_digest: 'a'.repeat(64) }))
 expect(vi.mocked(api.get).mock.calls.filter(([p]) => p === `${base}/sources/1`)).toHaveLength(1)
 expect(await screen.findByText('已保存规则存档，未启用计时')).toBeInTheDocument()
}, 90000)
it('来源变化保存失败后清空旧参数并禁止直接再保存', async () => {
 await form(); vi.mocked(api.post).mockRejectedValue(new ApiError(422, { code: 'PUBLIC_OUTING_REVIEW_INVALID', message: '原规则已变化，请重新读取参数后再保存' }))
 fireEvent.click(screen.getByRole('button', { name: '保存规则存档' }))
 await screen.findAllByText('原规则已变化，请重新读取参数后再保存')
 expect(screen.queryByText('原外出规则（编号 1）')).not.toBeInTheDocument(); expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
}, 90000)
it('更换来源清除已读取的参数', async () => {
 await form(); await pick('原公出规则', '另一规则'); expect(screen.queryByText('原外出规则（编号 1）')).not.toBeInTheDocument(); expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
}, 90000)
it('原保存内容可查看，清楚区分待核对和已启用', async () => {
 vi.mocked(api.get).mockResolvedValue([row]); render(<App><PublicOutingRuleVersionsPanel {...props} /></App>)
 expect(await screen.findByText('需要重新核对')).toBeInTheDocument(); fireEvent.click(screen.getByRole('button', { name: '查看已保存内容' }))
 expect(await screen.findByText('原外出规则（编号 1）')).toBeInTheDocument(); expect(screen.getByText('原规则已变化，原保存内容保留')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '启用' })).not.toBeInTheDocument(); expect(screen.queryByRole('button', { name: '删除' })).not.toBeInTheDocument()
}, 90000)
it('保存时的内容损坏不显示成可信参数，员工名单不齐不能保存', async () => {
 vi.mocked(api.get).mockResolvedValue([{ ...row, snapshot_verified: false, employee_ids: null }]); render(<App><PublicOutingRuleVersionsPanel {...props} candidatesReady={false} /></App>)
 expect(screen.getByRole('button', { name: '保存公出规则存档' })).toBeDisabled(); await screen.findByText('名单待核对'); fireEvent.click(screen.getByRole('button', { name: '查看已保存内容' }))
 expect(await screen.findByText('保存内容的核对信息或范围异常，暂不能确认参数；原资料未改写。')).toBeInTheDocument(); expect(screen.queryByText('原外出规则（编号 1）')).not.toBeInTheDocument()
}, 90000)
