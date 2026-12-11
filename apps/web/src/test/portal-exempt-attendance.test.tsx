import { App } from 'antd'
import { render, screen, fireEvent, cleanup, within } from '@testing-library/react'
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import PortalPage from '../pages/PortalPage'
import { api } from '../api/client'
vi.mock('../api/client', async () => ({ ...await vi.importActual<typeof import('../api/client')>('../api/client'), api: { get: vi.fn(), post: vi.fn() } }))
let day: Record<string, unknown>
beforeEach(() => {
 day = { work_date: '2026-11-02', standard_minutes: 480, actual_minutes: 300, outing_minutes: null, trip_minutes: 90, ot_minutes: 0, late_minutes: 0, early_leave_minutes: 180, is_absent: false, is_missing_punch: false, exceptions: 'early_leave', needs_recalculation: false }
 vi.mocked(api.get).mockImplementation(async path => path.includes('/attendance/summary') ? { period: '2026-11', summary: { worked_days: 1, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 180, ot_hours: 0 }, days: [day] } : path.includes('/capabilities') ? { items: [] } : [])
})
afterEach(() => { cleanup(); vi.resetAllMocks() })
it('还没有日报时也能查看本月已经生效的班次', async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.includes('/attendance/summary')) {
      const period = new URLSearchParams(path.split('?')[1]).get('period')
      return { period, summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 },
        days: [], schedule: [{ work_date: period + '-18', shift_id: 11, shift_name: '演示早班' }] }
    }
    if (path.includes('/attendance/secondment-schedule')) return { rows: [], shifts: [] }
    if (path.includes('/attendance/calendar')) return { period: new URLSearchParams(path.split('?')[1]).get('period'), punches: [], leave: [], overtime: [] }
    return path.includes('/capabilities') ? { items: [] } : []
  })
  await openAttendance()
  expect(await screen.findByText('演示早班')).toBeInTheDocument()
  expect(screen.getByRole('table', { name: /考勤月历/ })).toContainElement(screen.getByText('演示早班'))
})
async function openAttendance() { render(<App><PortalPage user={{user_id:3,username:"合成员工",employee_id:3,roles:["custom-role"],permissions:["portal:access"]}} /></App>); fireEvent.click(await screen.findByRole('tab', { name: '我的考勤' })) }
it('原始打卡0小时和缺卡保留，显示豁免后8小时与处理标记', async () => {
 day.actual_minutes=0;day.is_missing_punch=true;day.exceptions='missing_punch';day.early_leave_minutes=0;day.attendance_result={standard_minutes:480,actual_minutes:480,late_minutes:0,early_leave_minutes:0,is_absent:false,is_missing_punch:false,exceptions:null,leave_minutes:0,is_full_attendance:true}
 await openAttendance();expect(await screen.findByText('8.0')).toBeInTheDocument();expect(screen.getByText('0.0')).toBeInTheDocument();expect(screen.getByText('已按豁免处理')).toBeInTheDocument();expect(screen.queryByText('缺卡')).not.toBeInTheDocument()
})
it('豁免待重算仍提示待更新，保留上次结果供核对',async()=>{
 day.needs_recalculation=true;day.attendance_result={standard_minutes:480,actual_minutes:480,late_minutes:0,early_leave_minutes:0,is_absent:false,is_missing_punch:false,exceptions:null,leave_minutes:0,is_full_attendance:true};await openAttendance();expect(await screen.findByText('考勤待更新')).toBeInTheDocument();expect(screen.queryByText('正常')).not.toBeInTheDocument()
})
it('公出结果显示实际1小时并保留其余缺卡，不标成豁免全勤',async()=>{
 day.actual_minutes=0;day.is_missing_punch=true;day.exceptions='missing_punch';day.early_leave_minutes=0
 day.attendance_result={processing_kind:'public',standard_minutes:480,actual_minutes:60,late_minutes:0,early_leave_minutes:0,is_absent:false,is_missing_punch:true,exceptions:'missing_punch',leave_minutes:0,unproved_minutes:420}
 await openAttendance();expect(await screen.findByText('1.0')).toBeInTheDocument();expect(screen.getByText('已核对公出出勤')).toBeInTheDocument();expect(screen.getByText('缺卡')).toBeInTheDocument();expect(screen.queryByText('已按豁免处理')).not.toBeInTheDocument()
})
it('锁定核定只显示已确认的420分钟旷工，保留1小时出勤和缺卡',async()=>{
 day.actual_minutes=0;day.is_missing_punch=true;day.early_leave_minutes=0
 day.attendance_result={processing_kind:'closing',standard_minutes:480,actual_minutes:60,late_minutes:0,early_leave_minutes:0,is_absent:true,is_missing_punch:true,exceptions:'missing_punch,absent',leave_minutes:0,absent_minutes:420}
 await openAttendance();expect(await screen.findByText('1.0')).toBeInTheDocument();expect(screen.getByText('锁定时核定旷工420分钟')).toBeInTheDocument();expect(screen.getByText('缺卡')).toBeInTheDocument();expect(screen.queryByText('已按豁免处理')).not.toBeInTheDocument()
})
it('锁定依据待核对时显示考勤待更新，不显示核定完成标记',async()=>{
 day.needs_recalculation=true;day.attendance_result={processing_kind:'closing',standard_minutes:480,actual_minutes:60,late_minutes:0,early_leave_minutes:0,is_absent:true,is_missing_punch:true,exceptions:'missing_punch,absent',leave_minutes:0,absent_minutes:420}
 await openAttendance();expect(await screen.findByText('考勤待更新')).toBeInTheDocument();expect(screen.queryByText('锁定时核定旷工420分钟')).not.toBeInTheDocument()
})

it.each([
  { actual: 8, abnormal: true },
  { actual: 5, abnormal: false },
])('员工日报显示实际迟到 $actual 分钟，异常由顶层标记决定', async ({ actual, abnormal }) => {
  Object.assign(day, {
    actual_late_minutes: actual,
    actual_early_leave_minutes: 5,
    late_abnormal: abnormal,
    early_leave_abnormal: false,
    attendance_result: {
      processing_kind: 'public', standard_minutes: 480, actual_minutes: 300,
      late_minutes: 3, early_leave_minutes: 3, is_absent: false, is_missing_punch: false,
      exceptions: 'late,early', leave_minutes: 0,
    },
  })
  await openAttendance()
  const actualText = await screen.findByText(`迟到 ${actual} 分钟、早退 5 分钟`)
  const row = within(actualText.closest('tr')!)
  if (abnormal) {
    expect(row.getByText('迟到')).toBeInTheDocument()
    expect(row.queryByText('正常')).not.toBeInTheDocument()
  } else {
    expect(row.getByText('正常')).toBeInTheDocument()
    expect(row.queryByText('迟到')).not.toBeInTheDocument()
  }
  expect(row.queryByText('早退')).not.toBeInTheDocument()
  expect(row.queryByText('迟到3分')).not.toBeInTheDocument()
})
