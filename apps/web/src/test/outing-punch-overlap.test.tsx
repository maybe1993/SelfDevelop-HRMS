import { renderAttendance as render } from './attendanceTestRender'
// 预览不写考勤；本组明确使用全公司经办角色，权限反例另测。
import { App } from 'antd'
import { screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react'
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { OutingPunchOverlapPanel } from '../components/OutingPunchOverlapPanel'
import { api, ApiError } from '../api/client'
vi.mock('../api/client', async () => ({ ...await vi.importActual<typeof import('../api/client')>('../api/client'), api: { get: vi.fn(), post: vi.fn() } }))
const props = { employees: [{ id: 2, name: '演示甲' }], candidatesReady: true }
const scheme = { id: 7, name: '明确核对方案', digest: 'a'.repeat(64), last_event_id: 9, state: 'enabled', employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02' }
const metrics = { actual_minutes: 300, punch_work_minutes: 300, outing_coverage_minutes: 180, overlap_minutes: 180, outing_non_overlap_minutes: 0, outing_minutes: 90 }
const result = { preview_only: true, algorithm: 'outing-punch-overlap-preview-v1', scheme: { id: 7, name: scheme.name, digest: scheme.digest, event_id: 9 }, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02', input_digest: 'b'.repeat(64), as_of: '2026-11-23T10:00:00+08:00', message: '只核对覆盖，未改变出勤', totals: metrics, items: [{ employee_id: 2, employee_name: '演示甲', employee_no: 'E002', status: 'ready', totals: metrics, days: [{ date: '2026-11-02', status: 'ready', issues: [], ...metrics }] }] }
beforeEach(() => { vi.mocked(api.get).mockResolvedValue([scheme]); vi.mocked(api.post).mockResolvedValue(result) })
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.resetAllMocks() })
async function enter() {
 render(<App><OutingPunchOverlapPanel {...props} /></App>)
 fireEvent.click(screen.getByRole('button', { name: '外出与打卡重叠核对' }))
 await waitFor(() => expect(screen.getByRole('button', { name: '生成只读重叠核对' })).toBeEnabled())
 fireEvent.mouseDown(screen.getByLabelText('明确已启用的外出计时方案')); fireEvent.click(await screen.findByText('明确核对方案（2026-11-02至2026-11-02）', { selector: '.ant-select-item-option-content' }))
 fireEvent.mouseDown(screen.getByLabelText('核对员工')); fireEvent.click(await screen.findByText('演示甲', { selector: '.ant-select-item-option-content' }))
 fireEvent.change(screen.getByLabelText('核对开始日期'), { target: { value: '2026-11-02' } }); fireEvent.change(screen.getByLabelText('核对结束日期'), { target: { value: '2026-11-02' } })
}
async function run() { fireEvent.click(screen.getByRole('button', { name: '生成只读重叠核对' })); await screen.findByText('覆盖已核对，未改变出勤') }
it('名单不完整或方案加载失败不能生成，空方案不自动选择', async () => {
 vi.mocked(api.get).mockRejectedValue(new ApiError(503, { code: 'UNAVAILABLE', message: '方案读取失败' }))
 render(<App><OutingPunchOverlapPanel {...props} candidatesReady={false} /></App>); fireEvent.click(screen.getByText('外出与打卡重叠核对'))
 expect(await screen.findByText('方案读取失败')).toBeInTheDocument(); expect(screen.getByRole('button', { name: '生成只读重叠核对' })).toBeDisabled(); expect(api.post).not.toHaveBeenCalled()
})
it('明确方案、启用事件、员工和日期；只读结果分开展示，改日期清除', async () => {
 await enter(); expect(api.post).not.toHaveBeenCalled(); await run()
 expect(api.post).toHaveBeenCalledWith('/v1/attendance/outing-execution/punch-overlap-preview', { version_id: 7, expected_digest: scheme.digest, expected_event_id: 9, employee_ids: [2], start_date: '2026-11-02', end_date: '2026-11-02' })
 expect(screen.getByText('所选范围合计（分钟，彼此独立）')).toBeInTheDocument(); expect(screen.getByText('原日报实际出勤')).toBeInTheDocument(); expect(screen.getByText('仅外出覆盖的时长')).toBeInTheDocument(); expect(screen.getByText('既有外出单列')).toBeInTheDocument()
 fireEvent.change(screen.getByLabelText('核对结束日期'), { target: { value: '2026-11-03' } }); expect(screen.queryByText('所选范围合计（分钟，彼此独立）')).not.toBeInTheDocument()
})
it('待核对不显示0或不完整合计', async () => {
 vi.mocked(api.post).mockResolvedValue({ ...result, totals: null, items: [{ ...result.items[0], status: 'needs_review', totals: null, days: [{ date: '2026-11-02', status: 'needs_review', issues: ['缺卡待核对'] }] }] })
 await enter(); fireEvent.click(screen.getByText('生成只读重叠核对')); expect(await screen.findByText('资料待核对')).toBeInTheDocument(); expect(screen.getAllByText('待核对，不提供完整合计')).toHaveLength(6)
})
it('请求失败清除旧结果；窗口切回也要求重新核对', async () => {
 await enter(); await run(); fireEvent(window, new Event('focus')); expect(screen.queryByText('覆盖已核对，未改变出勤')).not.toBeInTheDocument()
 vi.mocked(api.post).mockRejectedValue(new ApiError(422, { code: 'CHANGED', message: '所选方案已暂停' })); fireEvent.click(screen.getByText('生成只读重叠核对')); expect(await screen.findByText('所选方案已暂停')).toBeInTheDocument(); expect(screen.queryByText('所选范围合计（分钟，彼此独立）')).not.toBeInTheDocument()
})
it.each(['employee', 'event', 'algorithm'])('错误响应身份不展示成功结果：%s', async bad => {
 const value = bad === 'employee' ? { ...result, employee_ids: [3] } : bad === 'event' ? { ...result, scheme: { ...result.scheme, event_id: 11 } } : { ...result, algorithm: 'other' }
 vi.mocked(api.post).mockResolvedValue(value); await enter(); fireEvent.click(screen.getByText('生成只读重叠核对')); expect(await screen.findByText('返回的方案、员工或日期与本次选择不一致，旧结果已清除，请重新核对。')).toBeInTheDocument(); expect(screen.queryByText('覆盖已核对，未改变出勤')).not.toBeInTheDocument()
})
it('输入变化后，迟到的旧请求不能恢复旧结果', async () => {
 let resolve!: (value: unknown) => void; vi.mocked(api.post).mockImplementation(() => new Promise(r => { resolve = r }))
 await enter(); fireEvent.click(screen.getByText('生成只读重叠核对')); await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
 fireEvent.change(screen.getByLabelText('核对结束日期'), { target: { value: '2026-11-03' } }); await act(async () => { resolve(result) }); expect(screen.queryByText('覆盖已核对，未改变出勤')).not.toBeInTheDocument()
})
it('定时复核发现来源摘要变化后清除结果，不自动采用新数字', async () => {
 let poll: (() => void) | undefined
 vi.spyOn(window, 'setInterval').mockImplementation(handler => { poll = handler as () => void; return 10001 as unknown as ReturnType<typeof setInterval> })
 await enter(); await run(); expect(poll).toBeDefined(); vi.mocked(api.post).mockResolvedValue({ ...result, input_digest: 'c'.repeat(64) })
 await act(async () => { poll!() }); await screen.findByText('核对依据已变化，旧结果已清除，请重新读取方案并生成。'); expect(screen.queryByText('覆盖已核对，未改变出勤')).not.toBeInTheDocument()
})
