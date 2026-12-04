import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { portalApi, type MyAttendanceSummary, type MyCalendarRecords } from '../api/portal'
import { MyAttendanceCalendar } from '../components/MyAttendanceCalendar'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
const period = '2028-02'
const day = '2028-02-29'
const data: MyAttendanceSummary = { period, summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0,
  late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 },
  schedule: [{ work_date: day, shift_id: 1, shift_name: '生产夜班' }],
  days: [{ work_date: day, standard_minutes: 480, actual_minutes: 420, ot_minutes: 60, late_minutes: 0,
    is_absent: false, is_missing_punch: false, exceptions: null }] }
const records: MyCalendarRecords = { period, punches: [{ work_date: day, punch_type: 'punch_out', punch_minute: 1560 }],
  leave: [{ start_date: '2028-02-28', end_date: day, start_minute: 1260, end_minute: 0 }],
  overtime: [{ start_date: day, end_date: '2028-03-01', start_minute: 1320, end_minute: 120 }] }

it('闰月按日期展示排班、跨夜打卡、已批时段和核定工时，零点结束不多计一天', async () => {
  vi.spyOn(portalApi, 'attendanceCalendar').mockResolvedValue(records)
  render(<MyAttendanceCalendar attendance={data} />)
  const last = within(screen.getByRole('cell', {name: day}))
  expect(await last.findByText('下班卡 次日 02:00')).toBeInTheDocument()
  expect(last.getByText('生产夜班')).toBeInTheDocument()
  expect(last.getByText('已批加班 22:00 至 24:00')).toBeInTheDocument()
  expect(last.getByText('出勤 7 小时')).toBeInTheDocument()
  expect(last.getByText('已计加班 1 小时')).toBeInTheDocument()
  expect(last.queryByText(/已批请假/)).not.toBeInTheDocument()
  expect(within(screen.getByRole('cell', {name:'2028-02-28'})).getByText('已批请假 21:00 至 24:00')).toBeInTheDocument()
})

it('读取打卡失败可重试，待更新的日报隐藏旧工时', async () => {
  vi.spyOn(portalApi, 'attendanceCalendar').mockRejectedValueOnce(new Error()).mockResolvedValue(records)
  render(<MyAttendanceCalendar attendance={{ ...data, days: [{ ...data.days[0], needs_recalculation: true }] }} />)
  fireEvent.click(await screen.findByRole('button', {name:'重新读取'}))
  expect(await screen.findByText('下班卡 次日 02:00')).toBeInTheDocument()
  expect(screen.getByText('日报待更新')).toBeInTheDocument()
  expect(screen.queryByText('已计加班 1 小时')).not.toBeInTheDocument()
})

it('海外员工在同一排班日看到两次当地凌晨一点半', async () => {
  const workDate = '2026-10-31'
  const punch = {work_date:workDate, punch_minute:1530, punch_type:'punch_out', local_timezone:'America/New_York'}
  vi.spyOn(portalApi,'attendanceCalendar').mockResolvedValue({period:'2026-10',leave:[],overtime:[],
    punches:[{...punch,occurred_at:'2026-11-01T05:30:00Z'},{...punch,occurred_at:'2026-11-01T06:30:00Z'}]})
  render(<MyAttendanceCalendar attendance={{...data,period:'2026-10'}} />)
  const dayCell = within(screen.getByRole('cell',{name:workDate}))
  expect(await dayCell.findByText(/次日 01:30.*05:30:00/)).toBeInTheDocument()
  expect(dayCell.getByText(/次日 01:30.*06:30:00/)).toBeInTheDocument()
})
