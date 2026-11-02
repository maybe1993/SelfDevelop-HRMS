import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { OvertimeSourceModal } from '../components/OvertimeSourceModal'
import { api } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => vi.clearAllMocks())
const data = { verified: true, can_cancel: true, message: '来源已核对', instance_id: 7, detail: { ot_date: '2026-11-02', start_time: '18:00', end_time: '20:00', hours: '2' }, status: 'approved' }
it('取消必须填写原因并再次确认', async () => {
 vi.mocked(api.get).mockResolvedValue(data); vi.mocked(api.post).mockResolvedValue({ id: 1 })
 render(<App><OvertimeSourceModal id={1} onClose={vi.fn()} onChanged={vi.fn()} /></App>)
 const input = await screen.findByLabelText('取消加班原因')
 expect(screen.getByRole('button', { name: '取消这条加班记录' })).toBeDisabled()
 fireEvent.change(input, { target: { value: '演示取消原因' } })
 fireEvent.click(screen.getByRole('button', { name: '取消这条加班记录' }))
 expect(api.post).not.toHaveBeenCalled()
 fireEvent.click(await screen.findByRole('button', { name: '确认取消记录' }))
 await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/overtime-records/1/cancel', { reason: '演示取消原因' }))
}, 20000)
it('历史来源未核对时不提供取消入口', async () => {
 vi.mocked(api.get).mockResolvedValue({ verified: false, can_cancel: false, message: '历史来源尚未核对' })
 render(<App><OvertimeSourceModal id={1} onClose={vi.fn()} onChanged={vi.fn()} /></App>)
 expect(await screen.findByText('历史来源尚未核对')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '取消这条加班记录' })).not.toBeInTheDocument()
}, 20000)
