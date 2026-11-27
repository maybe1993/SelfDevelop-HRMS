import { renderAttendance as render } from './attendanceTestRender'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { api, ApiError } from '../api/client'
import { ExemptReviewVersionsPanel } from '../components/ExemptReviewVersionsPanel'
vi.mock('../api/client', async original => ({ ...await original<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
const base = '/v1/attendance/exempt-review-versions'
const snapshot = { id: 1, target_type: 'department', target_id: 1, reason: '合成原因', no_punch_display: false }
const catalog = [{ id: 1, key: 'personal', name: '事假' }, { id: 2, key: 'annual', name: '年假' }]
const row = { id: 1, source_id: 1, version: 1, snapshot, snapshot_verified: true, employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30', created_by: 1, created_at: '2026-11-20T08:00:00Z', state: 'needs_review', message: '原设置已变化，原保存内容保留' }
const props = { employees: [{ id: 2, name: '合成员工' }], candidatesReady: true, sources: [{ id: 1, name: '原豁免设置一', status: 'active' }, { id: 2, name: '另一规则', status: 'active' }] }
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.get).mockImplementation(async path => path === base ? [] : { snapshot, digest: 'a'.repeat(64), catalog, catalog_digest: 'b'.repeat(64) }); vi.mocked(api.post).mockResolvedValue({ idempotent: false }) })
async function pick(label: string, text: string) { fireEvent.mouseDown(screen.getByLabelText(label)); fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' })) }
async function form() {
 render(<App><ExemptReviewVersionsPanel {...props} /></App>); await waitFor(() => expect(screen.getByRole('button', { name: '保存豁免规则存档' })).not.toBeDisabled()); fireEvent.click(screen.getByRole('button', { name: '保存豁免规则存档' }))
 await pick('原豁免设置', '原豁免设置一'); await pick('选择员工', '合成员工')
 fireEvent.change(screen.getByLabelText('适用开始日期'), { target: { value: '2026-11-01' } }); fireEvent.change(screen.getByLabelText('适用结束日期'), { target: { value: '2026-11-30' } })
 expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
 fireEvent.click(screen.getByRole('button', { name: '读取原设置内容' })); await screen.findByText('合成原因')
}
it('必须先展示原参数，保存携带所读摘要，不悄悄重新取新参数', async () => {
 await form(); fireEvent.click(screen.getByRole('button', { name: '保存规则存档' }))
 await waitFor(() => expect(api.post).toHaveBeenCalledWith(base, { source_id: 1, employee_ids: [2], effective_from: '2026-11-01', effective_to: '2026-11-30', expected_digest: 'a'.repeat(64), policy: { punch_exempt: true, leave_type_keys: ['personal', 'annual'], expected_catalog_digest: 'b'.repeat(64) } }))
 expect(vi.mocked(api.get).mock.calls.filter(([p]) => p === `${base}/sources/1`)).toHaveLength(1)
 expect(await screen.findByText('已保存规则存档，未启用豁免')).toBeInTheDocument()
}, 90000)
it('来源变化保存失败后清空旧参数并禁止直接再保存', async () => {
 await form(); vi.mocked(api.post).mockRejectedValue(new ApiError(422, { code: 'EXEMPT_REVIEW_INVALID', message: '原设置已变化，请重新读取参数后再保存' }))
 fireEvent.click(screen.getByRole('button', { name: '保存规则存档' }))
 await screen.findAllByText('原设置已变化，请重新读取参数后再保存')
 expect(screen.queryByText('合成原因')).not.toBeInTheDocument(); expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
}, 90000)
it('更换来源清除已读取的参数', async () => {
 await form(); await pick('原豁免设置', '另一规则'); expect(screen.queryByText('合成原因')).not.toBeInTheDocument(); expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
}, 90000)
it('原保存内容可查看，清楚区分待核对和已启用', async () => {
 vi.mocked(api.get).mockResolvedValue([row]); render(<App><ExemptReviewVersionsPanel {...props} /></App>)
 expect(await screen.findByText('需要重新核对')).toBeInTheDocument(); fireEvent.click(screen.getByRole('button', { name: '查看核对记录' }))
 expect(await screen.findByText('合成原因')).toBeInTheDocument(); expect(screen.getByText('原设置已变化，原保存内容保留')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '启用' })).not.toBeInTheDocument(); expect(screen.queryByRole('button', { name: '删除' })).not.toBeInTheDocument()
}, 90000)
it('保存时的内容损坏不显示成可信参数，员工名单不齐不能保存', async () => {
 vi.mocked(api.get).mockResolvedValue([{ ...row, snapshot_verified: false, employee_ids: null }]); render(<App><ExemptReviewVersionsPanel {...props} candidatesReady={false} /></App>)
 expect(screen.getByRole('button', { name: '保存豁免规则存档' })).toBeDisabled(); await screen.findByText('名单待核对'); fireEvent.click(screen.getByRole('button', { name: '查看核对记录' }))
 expect(await screen.findByText('记录核对信息或范围异常，暂不能确认内容；原资料未改写。')).toBeInTheDocument(); expect(screen.queryByText('合成原因')).not.toBeInTheDocument()
}, 90000)

it('旧来源请求不能覆盖新选择', async () => {
 let resolve!: (x: unknown) => void
 vi.mocked(api.get).mockImplementation(async path => path === base ? [] : new Promise(r => { resolve = r }))
 render(<App><ExemptReviewVersionsPanel {...props} /></App>); await waitFor(() => expect(screen.getByRole('button', { name: '保存豁免规则存档' })).not.toBeDisabled()); fireEvent.click(screen.getByRole('button', { name: '保存豁免规则存档' }))
 await pick('原豁免设置', '原豁免设置一');fireEvent.click(screen.getByRole('button', { name: '读取原设置内容' }))
 await waitFor(() => expect(resolve).toBeDefined());await pick('原豁免设置','另一规则');resolve({ snapshot, digest: 'a'.repeat(64), catalog, catalog_digest: 'b'.repeat(64) })
 await waitFor(() => expect(screen.queryByText('合成原因')).not.toBeInTheDocument());expect(screen.getByRole('button', { name: '保存规则存档' })).toBeDisabled()
},90000)

it.each([403,503])('版本列表读取失败%s时不开放保存，明确重试后才能继续', async status => {
 vi.mocked(api.get).mockRejectedValueOnce(new ApiError(status,{code:'SYNTHETIC',message:'合成版本读取失败'})).mockResolvedValue([])
 render(<App><ExemptReviewVersionsPanel {...props} /></App>);await screen.findByText('合成版本读取失败')
 expect(screen.getByRole('button',{name:'保存豁免规则存档'})).toBeDisabled();expect(api.post).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole('button',{name:'重 试'}));await waitFor(()=>expect(screen.getByRole('button',{name:'保存豁免规则存档'})).not.toBeDisabled())
},90000)

it('全勤新参数默认豁免打卡和全部启用假别，可取消打卡豁免', async () => {
 await form();expect(screen.getByRole('checkbox',{name:'豁免打卡，按排班计预估出勤'})).toBeChecked()
 expect(screen.getByLabelText('不扣考勤出勤的假别')).toBeInTheDocument();fireEvent.click(screen.getByRole('checkbox',{name:'豁免打卡，按排班计预估出勤'}))
 fireEvent.click(screen.getByRole('button',{name:'保存规则存档'}));await waitFor(()=>expect(api.post).toHaveBeenCalledWith(base,expect.objectContaining({policy:expect.objectContaining({punch_exempt:false,leave_type_keys:['personal','annual']})})))
},90000)
