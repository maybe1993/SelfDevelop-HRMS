import { renderAttendance as render } from './attendanceTestRender'
// 预览不写考勤；本组明确使用全公司经办角色，权限反例另测。
import { App } from 'antd'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { PublicOutingPreviewPanel } from '../components/PublicOutingPreviewPanel'
vi.mock('../api/client', async original => ({ ...await original<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
const plans = [{ id: 7, version: 1, digest: 'a'.repeat(64), effective_from: '2026-11-01', effective_to: '2026-11-30', snapshot: { name: '出差排班日草稿', scenario: 'business_trip', method: 'schedule_day' } }]
const data = { preview_only: true, business_type: 'business_trip', as_of: '2026-11-18T10:00:00+08:00', input_digest: 'first', rule_version: { id: 12, version: 2, digest: 'b'.repeat(64), employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30' }, plan_name: '出差排班日草稿', plan_version: 1, source_name: '供核对外出规则', source_settings: { min_minutes: 300, step_minutes: 30, max_minutes: 60, punch_required: true, count_rest_days: true }, message: '不是实际出勤或工资分钟', items: [{ employee_id: 2, employee_name: '演示员工', employee_no: 'E002', status: 'ready', total_minutes: 0, days: [] }] }
const reviews = [{ id: 12, version: 2, digest: 'b'.repeat(64), source_id: 1, snapshot_verified: true, state: 'review_only', snapshot: { name: '固定出差记录', kind: 'trip' }, employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30' }]
const props = { employees: [{ id: 2, name: '演示员工' }], candidatesReady: true, sources: [{ id: 1, name: '供核对外出规则', kind: 'trip', status: 'active' }] }
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.get).mockImplementation(async path => path === '/v1/attendance/settings/day-policies' ? plans : reviews); vi.mocked(api.post).mockResolvedValue(data) })
afterEach(() => vi.restoreAllMocks())
async function open() {
 render(<App><PublicOutingPreviewPanel byVersion trip {...props} /></App>)
 fireEvent.click(screen.getByRole('button', { name: '出差覆盖时段预览' }))
 await waitFor(() => expect(screen.getByRole('button', { name: '生成出差预览' })).toBeEnabled())
 for (const [label, text] of [['本次预览的出差归属版本', '出差排班日草稿 · 第1版 · 2026-11-01至2026-11-30'], ['本次出差规则存档（只选一份）', '固定出差记录 · 第2版 · 2026-11-01至2026-11-30'], ['员工', '演示员工']]) {
  fireEvent.mouseDown(screen.getByLabelText(label)); fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' }))
 }
 fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2026-11-02' } }); fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-11-02' } })
 fireEvent.click(screen.getByRole('button', { name: '生成出差预览' }))
}
it('可核对零分钟明确显示，草稿仅预览且携带摘要，改日期清除结果', async () => {
 await open(); expect(await screen.findByText('预估已核对，未计入考勤')).toBeInTheDocument(); expect(screen.getByText('0', { selector: 'td' })).toBeInTheDocument()
 expect(api.post).toHaveBeenCalledWith('/v1/attendance/public-outing-rule-versions/trip-preview', { rule_version_id: 12, expected_rule_digest: 'b'.repeat(64), day_version_id: 7, expected_day_digest: 'a'.repeat(64), employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02' })
 expect(screen.queryByRole('button', { name: '启用' })).not.toBeInTheDocument()
 fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-11-03' } }); expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
it('待核对不伪装成0或完整合计', async () => {
 vi.mocked(api.post).mockResolvedValue({ ...data, items: [{ ...data.items[0], status: 'needs_review', total_minutes: null, days: [{ date: '2026-11-02', status: 'needs_review', candidate_minutes: null, covered_minutes: null, deducted_leave_minutes: null, issues: ['公出取消生效记录不完整'], intervals: [], sources: [{ record_id: 1, instance_id: 2, kind: 'trip', status: 'cancelled', verified: false }], leave_sources: [], overtime_sources: [] }] }] })
 await open(); expect(await screen.findByText('待核对，不提供完整合计')).toBeInTheDocument(); expect(screen.queryByText('0', { selector: 'td' })).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button', { name: /展开行|Expand row/i })); expect(await screen.findByText('公出取消生效记录不完整')).toBeInTheDocument(); expect(screen.queryByText(/已取消，排除/)).not.toBeInTheDocument()
})
it('请求失败清除上次结果', async () => {
 await open(); await screen.findByText('预估已核对，未计入考勤'); vi.mocked(api.post).mockRejectedValue(new ApiError(404, { code: 'NOT_FOUND', message: '公出来源无法核对' }))
 fireEvent.click(screen.getByRole('button', { name: '生成出差预览' })); expect(await screen.findByText('公出来源无法核对')).toBeInTheDocument(); expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
it('依据复核变化时清除旧分钟', async () => {
 let check: (() => void) | undefined
 vi.spyOn(window, 'setInterval').mockImplementation(((fn: () => void) => { check = fn; return 123 }) as typeof window.setInterval)
 await open(); await screen.findByText('预估已核对，未计入考勤'); vi.mocked(api.post).mockResolvedValue({ ...data, input_digest: 'changed' }); check?.()
 expect(await screen.findByText('预览依据已变化，旧结果已清除，请重新核对。')).toBeInTheDocument(); expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
it('切回窗口需重新核对', async () => {
 await open(); await screen.findByText('预估已核对，未计入考勤'); fireEvent(window, new Event('focus'))
 expect(await screen.findByText('预览需要重新核对，请再次生成结果。')).toBeInTheDocument(); expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
it('名单不完整时不能开始预览', () => {
 render(<App><PublicOutingPreviewPanel byVersion trip {...props} candidatesReady={false} /></App>); expect(screen.getByRole('button', { name: '出差覆盖时段预览' })).toBeDisabled(); expect(api.get).not.toHaveBeenCalled()
})

it('返回另一份版本时拒绝显示成功结果', async () => {
 vi.mocked(api.post).mockResolvedValue({ ...data, rule_version: { ...data.rule_version, id: 99 } })
 await open(); expect(await screen.findByText('只读预览或所选版本标记无法核对，请重新加载版本后重试')).toBeInTheDocument(); expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
it('版本名单加载失败不能使用部分候选或生成预览', async () => {
 vi.mocked(api.get).mockImplementation(async path => { if (path.includes('rule-versions')) throw new ApiError(503, { code: 'SERVICE_UNAVAILABLE', message: '版本加载失败' }); return plans })
 render(<App><PublicOutingPreviewPanel byVersion trip {...props} /></App>); fireEvent.click(screen.getByRole('button', { name: '出差覆盖时段预览' }))
 expect(await screen.findByText('版本加载失败')).toBeInTheDocument(); expect(screen.getByRole('button', { name: '生成出差预览' })).toBeDisabled(); expect(api.post).not.toHaveBeenCalled()
})

it('返回外出结果时不能显示为出差预览成功', async () => {
 vi.mocked(api.post).mockResolvedValue({ ...data, business_type: 'outing' }); await open()
 expect(await screen.findByText('只读预览或所选版本标记无法核对，请重新加载版本后重试')).toBeInTheDocument()
 expect(screen.queryByText('预估已核对，未计入考勤')).not.toBeInTheDocument()
})
