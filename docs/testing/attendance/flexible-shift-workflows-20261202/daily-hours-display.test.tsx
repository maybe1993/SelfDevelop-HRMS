import { App } from 'antd'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import AttendanceRecordsPage from '../pages/AttendanceRecordsPage'
import { schedulingApi, type RecordRow } from '../api/scheduling'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('日报列表用中文显示整小时、带零头的出勤时间和分钟数', async () => {
  const example: RecordRow = {
    id: 1, employee_id: 1, employee_no: 'SH-075', employee_name: '工时演示员工',
    department_name: null, work_date: '2026-10-23', standard_minutes: 480, actual_minutes: 450,
    workday_ot_minutes: 0, restday_ot_minutes: 0, holiday_ot_minutes: 0, late_minutes: 30,
    early_leave_minutes: 30, leave_minutes: 0, is_absent: false, is_missing_punch: false, exceptions: null,
  }
  vi.spyOn(schedulingApi, 'records').mockResolvedValue({ total: 1, items: [example] })
  vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0, items: [] })
  render(<App><AttendanceRecordsPage /></App>)
  const row = within(await screen.findByRole('row', { name: /工时演示员工/ }, { timeout: 30000 }))
  expect(row.getByText('8 小时')).toBeVisible()
  expect(row.getByText('7 小时 30 分')).toBeVisible()
  expect(row.getByText('迟到30 分')).toBeVisible()
  expect(row.getByText('早退30 分')).toBeVisible()
})
