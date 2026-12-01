import { App } from 'antd'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import AttendanceReportPage from '../pages/AttendanceReportPage'
import { schedulingApi } from '../api/scheduling'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('查看来源年度的调休可用余额，分别核对每次转入的最后可用日期和过期未休时数', async () => {
  vi.spyOn(schedulingApi, 'monthlyReport').mockResolvedValue({ period: '2026-12', items: [] })
  vi.spyOn(schedulingApi, 'leaveQuotas').mockResolvedValue({ items: [{
    id: 73, employee_id: 80, employee_name: '调休测试员工', leave_type: 'rest', leave_type_label: '调休假',
    year: 2026, on_date: '2027-01-02', balance_unit: 'hour', granted_days: 1, used_days: 0,
    reserved_days: 0, remaining_days: 1, source: 'overtime', remark: null,
    granted_amount: 8, used_amount: 2, reserved_amount: 1, remaining_amount: 4, expired_unused_minutes: '60',
  }] })
  const first = { id: 1, work_date: '2026-11-21', effective_minutes: 120, rule_name: '休息日调休',
    rule_version: 2, compensatory_ratio: 1, changed_minutes: '120', credited_minutes: '120', created_at: '2026-11-22',
    expires_on: '2026-12-31', expired_unused_minutes: '60' }
  const credits = vi.spyOn(schedulingApi, 'overtimeCredits').mockResolvedValue({
    on_date: '2027-01-02', expired_unused_minutes: '60', items: [
      first, { ...first, id: 2, work_date: '2026-12-05', expires_on: null, expired_unused_minutes: '0' },
    ],
  })
  render(<App><AttendanceReportPage user={{ user_id: 1, username: '测试管理员', employee_id: null,
    roles: [], permissions: ['attendance:read', 'leave:read'], is_super: false }} /></App>)
  fireEvent.click(screen.getByText('假期额度'))
  const summary = (await screen.findByText('调休测试员工')).closest('tr')!
  expect(within(summary).getByText('4 小时')).toBeInTheDocument()
  expect(within(summary).getByText('60 分钟')).toBeInTheDocument()
  expect(within(summary).getByText('2027-01-02')).toBeInTheDocument()
  fireEvent.click(within(summary).getByRole('button', { name: '查看转入记录' }))
  const dialog = within(await screen.findByRole('dialog'))
  expect(await dialog.findByText(/该年度共有 60 分钟已过期未休/)).toBeInTheDocument()
  const expired = (await dialog.findByText('2026-11-21')).closest('tr')!
  const valid = dialog.getByText('2026-12-05').closest('tr')!
  expect(within(expired).getByText('2026-12-31')).toBeInTheDocument()
  expect(within(expired).getByText('60')).toBeInTheDocument()
  expect(within(valid).getByText('长期有效')).toBeInTheDocument()
  expect(within(valid).getByText('0')).toBeInTheDocument()
  expect(credits).toHaveBeenCalledWith(73)
})
