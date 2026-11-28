import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AttendanceWorkbenchPage from '../pages/AttendanceWorkbenchPage'
import { schedulingApi, type DailyAttendance } from '../api/scheduling'
function monthRows(start: string) {
 const date = new Date(start + 'T12:00:00'); const days = new Date(date.getFullYear(), date.getMonth() + 1, 0).getDate()
 return Array.from({ length: days * 20 }, (_, i) => ({ id: date.getMonth() * 1000 + i + 1, employee_id: i % 20 + 1,
  work_date: `${start.slice(0, 8)}${String(Math.floor(i / 20) + 1).padStart(2, '0')}`,
  standard_minutes: 480, actual_minutes: 480, workday_ot_minutes: i === days * 20 - 1 ? 60 : 0, restday_ot_minutes: 0, holiday_ot_minutes: 0,
  late_minutes: 0, early_leave_minutes: 0, is_absent: false, is_missing_punch: false, exceptions: null } as DailyAttendance))
}
function page(p: Parameters<typeof schedulingApi.listDaily>[0]) { const all = monthRows(p.start_date); const n = ((p.page ?? 1) - 1) * 200; return { total: all.length, items: all.slice(n, n + 200) } }
const open = () => render(<App><AttendanceWorkbenchPage /></App>)
beforeEach(() => {
 vi.spyOn(schedulingApi, 'listShifts').mockResolvedValue([])
 vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0 } as Awaited<ReturnType<typeof schedulingApi.recalculationStatus>>)
 vi.spyOn(schedulingApi, 'listDaily').mockImplementation(async p => page(p))
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('整月统计和月末人数包含后续页，加班不漏月末最后一人', async () => {
 open(); await screen.findByText('统计天数')
 const start = vi.mocked(schedulingApi.listDaily).mock.calls[0][0].start_date
 const count = monthRows(start).length
 expect(screen.getByText(String(count))).toBeInTheDocument()
 expect(screen.getAllByText('20 人')).toHaveLength(count / 20)
 expect(screen.getByText('加班 1 小时')).toBeInTheDocument()
})
it('后续页失败清空旧统计，明确提示并可完整重试', async () => {
 open(); await screen.findByText('统计天数')
 await waitFor(() => expect(screen.getByRole('button', { name: /刷新/ })).not.toHaveClass('ant-btn-loading'))
 vi.mocked(schedulingApi.listDaily).mockImplementation(async p => { if (p.page === 2) throw new Error('offline'); return page(p) })
 fireEvent.click(screen.getByRole('button', { name: /刷新/ }))
 await screen.findByText('本月考勤资料未完整读取'); expect(screen.queryByText('统计天数')).not.toBeInTheDocument(); expect(screen.queryByText('20 人')).not.toBeInTheDocument()
 vi.mocked(schedulingApi.listDaily).mockImplementation(async p => page(p)); fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }))
 await screen.findByText('统计天数'); expect(screen.queryByText('本月考勤资料未完整读取')).not.toBeInTheDocument()
})
it.each(['success', 'failure'])('月份切换后旧请求%s迟到不覆盖当前月份', async kind => {
 let finish: (v: Awaited<ReturnType<typeof schedulingApi.listDaily>>) => void = () => undefined
 let fail: (e: Error) => void = () => undefined
 let oldStart = ''
 vi.mocked(schedulingApi.listDaily).mockImplementation(p => {
  if (!oldStart) { oldStart = p.start_date; return new Promise((resolve, reject) => { finish = resolve; fail = reject }) }
  return Promise.resolve(page(p))
 })
 open(); await waitFor(() => expect(oldStart).not.toBe(''))
 fireEvent.click(screen.getByRole('button', { name: /下\s*月/ })); await screen.findByText('统计天数')
 const current = vi.mocked(schedulingApi.listDaily).mock.calls.find(c => c[0].start_date !== oldStart)![0]
 const expected = monthRows(current.start_date).length
 await act(async () => { if (kind === 'success') finish(page({ start_date: oldStart, end_date: oldStart, page: 1 })); else fail(new Error('old month failed')) })
 expect(screen.getByText(String(expected))).toBeInTheDocument(); expect(screen.queryByText('本月考勤资料未完整读取')).not.toBeInTheDocument()
})
it('刷新时先隐藏旧月合计，后续页完成前不展示部分资料', async () => {
 open(); await screen.findByText('统计天数'); let resolve: (v: Awaited<ReturnType<typeof schedulingApi.listDaily>>) => void = () => undefined
 // AntD 按钮的加载动画可能晚于统计出现结束；确认能点击后再模拟刷新。
 await waitFor(() => expect(screen.getByRole('button', { name: /刷新/ })).not.toHaveClass('ant-btn-loading'))
 vi.mocked(schedulingApi.listDaily).mockImplementation(p => p.page === 2 ? new Promise(r => { resolve = r }) : Promise.resolve(page(p)))
 fireEvent.click(screen.getByRole('button', { name: /刷新/ })); await waitFor(() => expect(screen.queryByText('统计天数')).not.toBeInTheDocument())
 await waitFor(() => expect(vi.mocked(schedulingApi.listDaily).mock.calls.at(-1)![0].page).toBe(2))
 const p = vi.mocked(schedulingApi.listDaily).mock.calls.at(-1)![0]
 await act(async () => resolve(page(p))); await screen.findByText('统计天数')
})
