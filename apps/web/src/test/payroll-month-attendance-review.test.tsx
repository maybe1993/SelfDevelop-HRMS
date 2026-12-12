import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import * as staffOptions from '../utils/staff-options'
import { PayrollAttendanceReview } from '../components/PayrollAttendanceReview'

configure({ asyncUtilTimeout: 60000 })
afterEach(() => { cleanup(); vi.restoreAllMocks() })

const dates = { start_date: '2026-10-26', end_date: '2026-11-25' }
const ready = {
  employee_id: 54, employee_name: '跨月考勤样本', pay_month: '2026-11', period_name: '每月26日起',
  ...dates, status: 'ready', locked_periods: [{ start_date:'2026-10-31', end_date:'2026-10-31' }],
  totals: { days_with_record:31, scheduled_days:31, standard_minutes:14880, actual_minutes:14400,
    leave_minutes:0, payable_overtime_minutes:0, late_minutes:0, early_leave_minutes:0, missing_punch_days:1, confirmed_absent_minutes:480, closing_days:1 },
  days: [{ work_date:'2026-10-31', source:'closing', locked:true, standard_minutes:480, actual_minutes:0,
    leave_minutes:0, missing_punch:true, confirmed_absent_minutes:480 }],
}

it('员工只读取本人，换到需核对的工资月份后清掉旧结果', async () => {
  const staff = vi.spyOn(staffOptions,'loadStaffOptions')
  const get = vi.spyOn(api,'get').mockResolvedValueOnce(ready).mockResolvedValueOnce({
    ...ready, pay_month:'2026-12', status:'review', start_date:null, end_date:null, locked_periods:[], days:[], totals:null, message:'请先指定本月考勤日期。' })
  const post = vi.spyOn(api,'post')
  render(<PayrollAttendanceReview own initialMonth="2026-11" close={vi.fn()} />)
  expect(await screen.findByText('14400 分钟')).toBeInTheDocument()
  expect(screen.getByText('锁定时核定')).toBeInTheDocument()
  expect(screen.getByText(/2026-10-26 至 2026-11-25/)).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith('/v1/my/attendance/payroll-month-review?pay_month=2026-11')
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('考勤对应的工资月份'),{target:{value:'2026-12'}})
  expect(await screen.findByText('请先指定本月考勤日期。')).toBeInTheDocument()
  expect(screen.queryByText('14400 分钟')).not.toBeInTheDocument()
  expect(staff).not.toHaveBeenCalled(); expect(post).not.toHaveBeenCalled()
})

it('人事从有权限的名单选择员工后才读取该员工的考勤',async () => {
  const staff = vi.spyOn(staffOptions,'loadStaffOptions').mockResolvedValue([{ id:54, name:'跨月考勤样本', employee_no:'RW054' }])
  const get=vi.spyOn(api,'get').mockResolvedValue(ready)
  render(<PayrollAttendanceReview initialMonth="2026-11" close={vi.fn()} />)
  expect(staff).toHaveBeenCalledWith('attendance'); expect(get).not.toHaveBeenCalled()
  fireEvent.mouseDown(screen.getByRole('combobox',{name:'核对员工'}))
  fireEvent.click(await screen.findByText('跨月考勤样本（RW054）'))
  expect(await screen.findByText('14400 分钟')).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith('/v1/attendance/payroll-month-review?pay_month=2026-11&employee_id=54')
})

it('员工核对实际迟到和早退，工资公式可用的分钟另列', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ ...ready, totals: { ...ready.totals, late_minutes: 3,
    punctuality: { actual_late_minutes: 8, actual_early_leave_minutes: 5, late_days: 1, early_leave_days: 0 } } })
  render(<PayrollAttendanceReview own initialMonth="2026-11" close={vi.fn()} />)
  await waitFor(() => expect(screen.getByText('已记录的实际迟到 8 分钟，早退 5 分钟')).toBeVisible(), { timeout: 10000 })
  expect(screen.getByText(/迟到异常 1 天，早退异常 0 天/)).toBeVisible()
  expect(screen.getByText('工资公式可用的迟到分钟')).toBeVisible()
  expect(screen.getByText('3 分钟')).toBeVisible()
})
