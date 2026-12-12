import { beforeEach, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
const writer = { user_id: 5, username: '合成考勤管理员', employee_id: 5, roles: ['custom'], permissions: ['attendance:read', 'attendance:write'] }
const reader = { ...writer, permissions: ['attendance:read'] }
import { OvertimeSourceModal } from '../components/OvertimeSourceModal'
import { api } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => vi.clearAllMocks())
const data = { verified: true, can_cancel: true, message: '来源已核对', instance_id: 7, detail: { ot_date: '2026-11-02', start_time: '18:00', end_time: '20:00', hours: '2' }, status: 'approved' }
it('取消必须填写原因并再次确认', async () => {
 vi.mocked(api.get).mockResolvedValue(data); vi.mocked(api.post).mockResolvedValue({ id: 1 })
 render(<App><AttendanceAccessProvider user={writer}><OvertimeSourceModal id={1} onClose={vi.fn()} onChanged={vi.fn()} /></AttendanceAccessProvider></App>)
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
 render(<App><AttendanceAccessProvider user={writer}><OvertimeSourceModal id={1} onClose={vi.fn()} onChanged={vi.fn()} /></AttendanceAccessProvider></App>)
 expect(await screen.findByText('历史来源尚未核对')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '取消这条加班记录' })).not.toBeInTheDocument()
}, 20000)

const view = (id: number, user = writer) => <App><AttendanceAccessProvider user={user}><OvertimeSourceModal id={id} onClose={vi.fn()} onChanged={vi.fn()} /></AttendanceAccessProvider></App>
it('确认期间改为只读时撤掉弹窗，原记录返回可取消也不能继续', async () => {
 vi.mocked(api.get).mockResolvedValue(data)
 const page = render(view(1))
 fireEvent.change(await screen.findByLabelText('取消加班原因'), { target: { value: '原记录有误' } })
 fireEvent.click(screen.getByRole('button', { name: '取消这条加班记录' }))
 await screen.findByRole('button', { name: '确认取消记录' })
 page.rerender(view(1, reader))
 await screen.findByText(data.message)
 await waitFor(() => expect(screen.queryByText('确认取消记录')).not.toBeInTheDocument())
 expect(screen.queryByLabelText('取消加班原因')).not.toBeInTheDocument()
 expect(screen.queryByText('取消这条加班记录')).not.toBeInTheDocument()
 expect(api.post).not.toHaveBeenCalled()
}, 30000)
it('旧请求晚返回不覆盖新记录，切换记录不会沿用取消原因', async () => {
 let finish!: (value: typeof data) => void
 vi.mocked(api.get).mockImplementationOnce(() => new Promise<typeof data>(resolve => { finish = resolve }))
  .mockResolvedValueOnce({ ...data, message: '第二条记录' }).mockResolvedValueOnce({ ...data, message: '第三条记录' })
 const page = render(view(1))
 page.rerender(view(2))
 await screen.findByText('第二条记录')
 await act(async () => { finish(data) })
 expect(screen.queryByText(data.message)).not.toBeInTheDocument()
 fireEvent.change(screen.getByLabelText('取消加班原因'), { target: { value: '只适用第二条' } })
 page.rerender(view(3))
 await screen.findByText('第三条记录')
 expect(screen.getByLabelText('取消加班原因')).toHaveValue('')
 expect(screen.getByRole('button', { name: '取消这条加班记录' })).toBeDisabled()
 expect(api.post).not.toHaveBeenCalled()
}, 30000)
