import { App } from 'antd'
import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import PortalPage from '../pages/PortalPage'
import { api } from '../api/client'
vi.mock('../api/client', async () => ({ ...await vi.importActual<typeof import('../api/client')>('../api/client'), api: { get: vi.fn(), post: vi.fn() } }))
let day: Record<string, unknown>
beforeEach(() => {
 day = { work_date: '2026-11-02', standard_minutes: 480, actual_minutes: 300, outing_minutes: 90, ot_minutes: 0, late_minutes: 0, early_leave_minutes: 180, is_absent: false, is_missing_punch: false, exceptions: 'early_leave', needs_recalculation: false }
 vi.mocked(api.get).mockImplementation(async path => path.includes('/attendance/summary') ? { period: '2026-11', summary: { worked_days: 1, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 180, ot_hours: 0 }, days: [day], pending_recalculation_days: day.needs_recalculation ? 1 : 0 } : path.includes('/capabilities') ? { items: [] } : [])
})
afterEach(() => { cleanup(); vi.resetAllMocks() })
async function openAttendance() { render(<App><PortalPage user={{user_id:3,username:"合成员工",employee_id:3,roles:["custom-role"],permissions:["portal:access"]}} /></App>); fireEvent.click(await screen.findByRole('tab', { name: '我的考勤' })) }
it('外出单列90分钟与出勤5小时分别显示，仍显示早退180分', async () => {
 await openAttendance(); expect(await screen.findByText('早退180分')).toBeInTheDocument(); expect(screen.getByText('5.0')).toBeInTheDocument(); expect(screen.getByText(/90分钟/)).toBeInTheDocument(); expect(screen.getByText(/仅供统计，实际出勤请看当天结果/)).toBeInTheDocument(); expect(screen.queryByText('正常')).not.toBeInTheDocument()
})
it('待重算不显示旧外出为有效分钟或正常状态', async () => {
 day.needs_recalculation = true; await openAttendance(); expect(await screen.findByText('考勤待更新')).toBeInTheDocument(); expect(screen.getAllByText('待重算')).toHaveLength(2); expect(screen.queryByText(/90分钟/)).not.toBeInTheDocument(); expect(screen.queryByText('正常')).not.toBeInTheDocument()
})
it('考勤待重算时告诉员工找谁，刷新后显示更新结果', async () => {
  day.needs_recalculation = true
  await openAttendance()
  expect(await screen.findByText('请联系考勤管理员核对并重新计算。完成后，点击「刷新」查看结果。')).toBeInTheDocument()
  day.needs_recalculation = false
  fireEvent.click(screen.getByRole('button', { name: /刷新/ }))
  expect(await screen.findByText('早退180分')).toBeInTheDocument()
  expect(screen.queryByText('请联系考勤管理员核对并重新计算。完成后，点击「刷新」查看结果。')).not.toBeInTheDocument()
})
it('未接入外出仍显示早退，不把空值当可靠0', async () => {
 day.outing_minutes = null; await openAttendance(); expect(await screen.findByText('早退180分')).toBeInTheDocument(); expect(screen.getAllByText('暂无单列统计')).toHaveLength(2); expect(screen.queryByText(/0分钟/)).not.toBeInTheDocument(); expect(screen.queryByText('正常')).not.toBeInTheDocument()
})
