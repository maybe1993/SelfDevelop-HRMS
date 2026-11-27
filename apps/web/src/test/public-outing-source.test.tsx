import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { PublicOutingSourceModal } from '../components/PublicOutingSourceModal'
import { api } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => vi.clearAllMocks())
const data = { verified: true, can_cancel: true, message: '尚未用于考勤计时', instance_id: 7, kind: 'business_trip', detail: { start_date: '2026-11-02', end_date: '2026-11-03', destination: '合成目的地' }, status: 'approved' }
it('出差只显示原日期，不推算实际时刻；取消须有原因和确认', async () => {
 vi.mocked(api.get).mockResolvedValue(data); vi.mocked(api.post).mockResolvedValue({ id: 1 })
 render(<App><PublicOutingSourceModal recordId={1} onClose={vi.fn()} /></App>)
 expect(await screen.findByText('原申请只填日期，尚未确定实际时刻')).toBeInTheDocument()
 const input = await screen.findByLabelText('取消公出原因')
 expect(screen.getByRole('button', { name: '取消这条公出来源' })).toBeDisabled()
 fireEvent.change(input, { target: { value: '合成取消原因' } })
 fireEvent.click(screen.getByRole('button', { name: '取消这条公出来源' }))
 expect(api.post).not.toHaveBeenCalled()
 fireEvent.click(await screen.findByRole('button', { name: '确认取消来源' }))
 await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/public-outing-records/1/cancel', { reason: '合成取消原因' }))
}, 90000)
it('员工入口即使误返可取消，也没有管理取消按钮', async () => {
 vi.mocked(api.get).mockResolvedValue(data)
 render(<App><PublicOutingSourceModal requestId={7} onClose={vi.fn()} /></App>)
 expect(await screen.findByText('尚未用于考勤计时')).toBeInTheDocument()
 expect(api.get).toHaveBeenCalledWith('/v1/my/requests/7/public-outing-source')
 expect(screen.queryByRole('button', { name: '取消这条公出来源' })).not.toBeInTheDocument()
}, 90000)
it('历史来源没有生效记录时不能取消或称作已接入', async () => {
 vi.mocked(api.get).mockResolvedValue({ verified: false, can_cancel: false, message: '历史来源待核对' })
 render(<App><PublicOutingSourceModal recordId={1} onClose={vi.fn()} /></App>)
 expect(await screen.findByText('历史来源待核对')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '取消这条公出来源' })).not.toBeInTheDocument()
}, 90000)

it('新出差显示完整申报区间，仍明确单列分钟以日报核对为准', async () => {
 vi.mocked(api.get).mockResolvedValue({ ...data, detail: { ...data.detail, time_mode: 'specified', start_time: '22:00', end_time: '00:00' } })
 render(<App><PublicOutingSourceModal requestId={7} onClose={vi.fn()} /></App>)
 expect(await screen.findByText('2026-11-02 22:00 至 2026-11-03 00:00（申报时刻，单列分钟以日报核对为准）')).toBeInTheDocument()
 expect(screen.queryByText('原申请只填日期，尚未确定实际时刻')).not.toBeInTheDocument()
})
