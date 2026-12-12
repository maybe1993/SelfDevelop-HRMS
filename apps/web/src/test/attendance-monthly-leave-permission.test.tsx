import { App } from 'antd'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { CurrentUser } from '../api/client'
import { schedulingApi, type MonthlyReportRow } from '../api/scheduling'
import AttendanceReportPage from '../pages/AttendanceReportPage'

const attendanceReader: CurrentUser = {
  user_id: 12, username: '考勤查看人员', employee_id: null, roles: [], permissions: ['attendance:read'],
}
const leaveReader: CurrentUser = { ...attendanceReader, permissions: ['attendance:read', 'leave:read'] }
const summary = {
  employee_id: 4, employee_name: '月报演示员工', employee_no: 'MONTH04', department_name: '演示部门',
  period: '2026-10', should_come_days: 21, actual_days: 16.5, workday_ot_minutes: 65,
  restday_ot_minutes: 0, holiday_ot_minutes: 0, late_minutes: 5, early_leave_minutes: 0,
  absent_days: 0, missing_punch_days: 0, stored_summary_available: true,
}
const verified = {
  actual_days: 17.5, late_minutes: 5, early_leave_minutes: 0, absent_days: 1, missing_punch_days: 1,
}
const page = (user: CurrentUser) => <App><AttendanceReportPage user={user} /></App>
const employeeRow = async () => within(await screen.findByRole('row', { name: /月报演示员工/ }))
afterEach(() => { cleanup(); vi.restoreAllMocks() })

it.each([
  { label: '普通月报', closing: false, days: '16.5', leave: '事假: 0.5' },
  { label: '按日核定月报', closing: true, days: '17.5', leave: '病假: 1.5' },
])('$label 保留汇总，按请假查看权限显示假别', async ({ closing, days, leave }) => {
  const limited = {
    ...summary, uses_daily_closing: closing, attendance_result: closing ? verified : null,
  }
  const verifiedWithLeave = { ...verified, leave_days_by_type: { sick: 1.5 } }
  const full: MonthlyReportRow = {
    ...limited, leave_days_by_type: { personal: 0.5 },
    leave_type_labels: { personal: '事假', sick: '病假' },
    attendance_result: closing ? verifiedWithLeave : null,
  }
  const get = vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({
    period: summary.period, items: [limited as MonthlyReportRow],
  })
  const view = render(page(attendanceReader))
  let employee = await employeeRow()
  expect(employee.getByText(days)).toBeVisible()
  expect(employee.getByText('1 小时 5 分')).toBeVisible()
  expect(employee.getByText('无权查看请假明细')).toBeVisible()
  expect(employee.queryByText(/病假|事假/)).not.toBeInTheDocument()

  get.mockResolvedValue({ period: summary.period, items: [full] })
  view.rerender(page(leaveReader))
  employee = await employeeRow()
  expect(employee.getByText(leave)).toBeVisible()
  expect(employee.queryByText('无权查看请假明细')).not.toBeInTheDocument()
  if (closing) expect(employee.queryByText('事假: 0.5')).not.toBeInTheDocument()

  // 模拟仍携带假别字段的旧响应，权限收回后页面也不显示。
  view.rerender(page(attendanceReader))
  employee = await employeeRow()
  expect(employee.getByText(days)).toBeVisible()
  expect(employee.getByText('无权查看请假明细')).toBeVisible()
  expect(employee.queryByText(/病假|事假/)).not.toBeInTheDocument()
})

it('获准查看但响应缺少明细时，显示明细暂不可用', async () => {
  vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({
    period: summary.period, items: [summary as MonthlyReportRow],
  })
  render(page(leaveReader))
  expect((await employeeRow()).getByText('请假明细暂不可用')).toBeVisible()
})

it('月报按自定义名称展示，未找到的假别提示核对', async () => {
  vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({
    period: summary.period, items: [{ ...summary, leave_days_by_type: { care: 2, unknown_type: 1 },
      leave_type_labels: { care: '家庭照护假' } }],
  })
  render(page(leaveReader))
  const row = await employeeRow()
  expect(row.getByText('家庭照护假: 2')).toBeVisible()
  expect(row.getByText('假别待核对: 1')).toBeVisible()
  expect(row.queryByText(/care|unknown_type/)).not.toBeInTheDocument()
})
