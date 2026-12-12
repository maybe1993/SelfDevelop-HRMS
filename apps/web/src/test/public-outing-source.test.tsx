import { beforeEach, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
const writer = { user_id: 5, username: '合成考勤管理员', employee_id: 5, roles: ['custom'], permissions: ['attendance:read', 'attendance:write'] }
const reader = { ...writer, permissions: ['attendance:read'] }
import { PublicOutingSourceModal } from '../components/PublicOutingSourceModal'
import { api } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => vi.clearAllMocks())
const data = { verified: true, can_cancel: true, message: '已核对审批记录', instance_id: 7, kind: 'business_trip', detail: { start_date: '2026-11-02', end_date: '2026-11-03', destination: '合成目的地' }, status: 'approved' }
it('出差只显示原日期，不推算实际时刻；取消须有原因和确认', async () => {
 vi.mocked(api.get).mockResolvedValue(data); vi.mocked(api.post).mockResolvedValue({ id: 1 })
 render(<App><AttendanceAccessProvider user={writer}><PublicOutingSourceModal recordId={1} onClose={vi.fn()} /></AttendanceAccessProvider></App>)
 expect(await screen.findByText('原申请只填日期，尚未确定实际时刻')).toBeInTheDocument()
 const input = await screen.findByLabelText('取消公出原因')
 expect(screen.getByRole('button', { name: '取消这条外出或出差记录' })).toBeDisabled()
 fireEvent.change(input, { target: { value: '合成取消原因' } })
 fireEvent.click(screen.getByRole('button', { name: '取消这条外出或出差记录' }))
 expect(api.post).not.toHaveBeenCalled()
 fireEvent.click(await screen.findByRole('button', { name: '确认取消记录' }))
 await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/public-outing-records/1/cancel', { reason: '合成取消原因' }))
}, 90000)
it('员工入口即使误返可取消，也没有管理取消按钮', async () => {
 vi.mocked(api.get).mockResolvedValue(data)
 render(<App><AttendanceAccessProvider user={writer}><PublicOutingSourceModal requestId={7} onClose={vi.fn()} /></AttendanceAccessProvider></App>)
 expect(await screen.findByText('已核对审批记录')).toBeInTheDocument()
 expect(api.get).toHaveBeenCalledWith('/v1/my/requests/7/public-outing-source')
 expect(screen.queryByRole('button', { name: '取消这条外出或出差记录' })).not.toBeInTheDocument()
}, 90000)
it('历史来源没有生效记录时不能取消或称作已接入', async () => {
 vi.mocked(api.get).mockResolvedValue({ verified: false, can_cancel: false, message: '历史来源待核对' })
 render(<App><AttendanceAccessProvider user={writer}><PublicOutingSourceModal recordId={1} onClose={vi.fn()} /></AttendanceAccessProvider></App>)
 expect(await screen.findByText('历史来源待核对')).toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '取消这条外出或出差记录' })).not.toBeInTheDocument()
}, 90000)

it('新出差显示完整申报区间，仍明确单列分钟以日报核对为准', async () => {
 vi.mocked(api.get).mockResolvedValue({ ...data, detail: { ...data.detail, time_mode: 'specified', start_time: '22:00', end_time: '00:00' } })
 render(<App><AttendanceAccessProvider user={writer}><PublicOutingSourceModal requestId={7} onClose={vi.fn()} /></AttendanceAccessProvider></App>)
 expect(await screen.findByText('2026-11-02 22:00 至 2026-11-03 00:00（申报时刻，单列分钟以日报核对为准）')).toBeInTheDocument()
 expect(screen.queryByText('原申请只填日期，尚未确定实际时刻')).not.toBeInTheDocument()
})

const view = (id: number, user = writer) => <App><AttendanceAccessProvider user={user}><PublicOutingSourceModal recordId={id} onClose={vi.fn()} /></AttendanceAccessProvider></App>
it('确认期间改为只读时撤掉弹窗，原记录返回可取消也不能继续', async () => {
 vi.mocked(api.get).mockResolvedValue(data)
 const page = render(view(1))
 fireEvent.change(await screen.findByLabelText('取消公出原因'), { target: { value: '原记录有误' } })
 fireEvent.click(screen.getByRole('button', { name: '取消这条外出或出差记录' }))
 await screen.findByRole('button', { name: '确认取消记录' })
 page.rerender(view(1, reader))
 await screen.findByText(data.message)
 await waitFor(() => expect(screen.queryByText('确认取消记录')).not.toBeInTheDocument())
 expect(screen.queryByLabelText('取消公出原因')).not.toBeInTheDocument()
 expect(screen.queryByText('取消这条外出或出差记录')).not.toBeInTheDocument()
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
 fireEvent.change(screen.getByLabelText('取消公出原因'), { target: { value: '只适用第二条' } })
 page.rerender(view(3))
 await screen.findByText('第三条记录')
 expect(screen.getByLabelText('取消公出原因')).toHaveValue('')
 expect(screen.getByRole('button', { name: '取消这条外出或出差记录' })).toBeDisabled()
 expect(api.post).not.toHaveBeenCalled()
}, 30000)
