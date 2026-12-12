import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { PayrollReopenRevision, PayrollReopenTarget } from '../api/payroll-reopen'
import { RoleAccessProvider } from '../components/RoleAccess'
import TaskSalaryReview from '../components/TaskSalaryReview'

const path = '/v1/payroll/tasks/10/reopen'
const employee = '合成测试员工'
const period = '2026-12'
const title = `${period} ${employee}（S21）工资重开`
const user: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:reopen'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}
const original = { id: 21, employee_id: 42, employee_name: employee, employee_no: 'S21', period, status: 'locked',
  gross_pay: '1234.00', tax: '51.00', final_net_pay: '1183.00', items: [] }
const pending: PayrollReopenRevision = {
  id: 7, original_detail_id: original.id, status: 'pending_review', reason: '补充核对病假工资',
  operator: '登记操作人', created_at: '2026-12-12T08:04:00Z',
  cancelled_at: null, cancelled_by: null, cancel_reason: null,
}
const cancelled: PayrollReopenRevision = {
  ...pending, status: 'cancelled', cancelled_at: '2026-12-12T08:12:00Z',
  cancelled_by: '取消操作人', cancel_reason: '复核后取消登记',
}

let row: typeof original
let target: PayrollReopenTarget | null
beforeEach(() => {
  row = original
  target = { employee_id: row.employee_id, detail_id: row.id, status: 'eligible', can_register: true, revisions: [] }
  vi.spyOn(api, 'get').mockImplementation(async () => ({ task_id: 10, total: 1, read_token: 'a'.repeat(64), items: [row] }) as never)
  vi.spyOn(api, 'post').mockImplementation(async (url) => {
    if (url === `${path}/preview`) return { items: target ? [target] : [] } as never
    if (!target) throw new Error('测试资料缺少原工资。')
    if (url === `${path}/revisions`) {
      const receipt = { ...pending, unexpected_tax_amount: '隐藏字段金额' }
      target = { ...target, can_register: false, revisions: [receipt] }
      return receipt as never
    }
    if (url === `${path}/revisions/7/cancel`) {
      target = { ...target, can_register: true, revisions: [cancelled] }
      return cancelled as never
    }
    throw new Error('出现未声明的测试请求。')
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function view(access = user, status = 'locked') {
  return <ConfigProvider locale={zhCN}>
    <RoleAccessProvider user={access} read="payroll:read" permission="payroll:write">
      <TaskSalaryReview task={{ id: 10, period, status }} />
    </RoleAccessProvider>
  </ConfigProvider>
}
function openDetails() {
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
}
async function openReopen() {
  openDetails()
  fireEvent.click(await screen.findByRole('button', { name: '办理工资重开' }))
  const heading = await screen.findByText(title, { selector: '.ant-modal-title' })
  const dialog = heading.closest<HTMLElement>('[role="dialog"]')
  if (!dialog) throw new Error('缺少工资重开窗口。')
  return within(dialog)
}

it('从原锁定工资核对登记、回读和取消，两次操作保留历史和原工资', async () => {
  render(view())
  const ui = await openReopen()
  const register = await ui.findByRole('button', { name: '登记重开' })
  expect(register).toBeDisabled()
  expect(api.post).toHaveBeenCalledExactlyOnceWith(`${path}/preview`, { employee_ids: [42] })
  fireEvent.change(ui.getByLabelText('重开原因'), { target: { value: pending.reason } })
  fireEvent.click(register)
  await ui.findByText('已登记，待核对')
  expect(api.post).toHaveBeenNthCalledWith(2, `${path}/revisions`, {
    employee_id: 42, reason: pending.reason, request_key: expect.any(String),
  })
  expect(api.post).toHaveBeenNthCalledWith(3, `${path}/preview`, { employee_ids: [42] })
  expect(ui.getByText(/登记操作人/)).toBeInTheDocument()
  expect(ui.queryByText('隐藏字段金额')).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: /发放工资条|付款|重新试算/ })).not.toBeInTheDocument()
  fireEvent.change(ui.getByLabelText('取消原因'), { target: { value: cancelled.cancel_reason } })
  fireEvent.click(ui.getByRole('button', { name: '取消重开登记' }))
  await ui.findByText('已取消')
  expect(api.post).toHaveBeenNthCalledWith(4, `${path}/revisions/7/cancel`, {
    employee_id: 42, reason: cancelled.cancel_reason,
  })
  expect(api.post).toHaveBeenNthCalledWith(5, `${path}/preview`, { employee_ids: [42] })
  expect(ui.getByText(/登记操作人/)).toBeInTheDocument()
  expect(ui.getByText(/取消操作人/)).toBeInTheDocument()
  expect(ui.getByText(/复核后取消登记/)).toBeInTheDocument()
  expect(screen.getByText(original.gross_pay)).toBeInTheDocument()
  expect(screen.getByText(original.tax)).toBeInTheDocument()
  expect(screen.getByText(original.final_net_pay)).toBeInTheDocument()
})

it.each([
  { label: '缺专权', access: { ...user, permissions: ['payroll:read'] }, status: 'locked', rowStatus: 'locked', period },
  { label: '金额遮蔽', access: { ...user, field_visibility: { 'payroll:view_amount': { payroll: 'masked' as const } } },
    status: 'locked', rowStatus: 'locked', period },
  { label: '批次未锁定', access: user, status: 'calculated', rowStatus: 'locked', period },
  { label: '明细未锁定', access: user, status: 'locked', rowStatus: 'draft', period },
  { label: '非原批月份', access: user, status: 'locked', rowStatus: 'locked', period: '2026-11' },
])('$label 时不显示重开入口及记录', async ({ access, status, rowStatus, period: originalPeriod }) => {
  row = { ...original, status: rowStatus, period: originalPeriod }
  render(view(access, status))
  openDetails()
  await screen.findByText(employee)
  expect(screen.queryByRole('button', { name: '办理工资重开' })).not.toBeInTheDocument()
  expect(screen.queryByText(/登记操作人|补充核对病假工资/)).not.toBeInTheDocument()
  if (access.field_visibility?.['payroll:view_amount']?.payroll === 'masked') {
    expect(screen.queryByText(original.gross_pay)).not.toBeInTheDocument()
  }
  expect(api.post).not.toHaveBeenCalled()
})

it('下月已试算时显示原因，已登记的历史仍可读和取消', async () => {
  target = { employee_id: original.employee_id, detail_id: original.id, status: 'next_month_started',
    can_register: false, revisions: [pending] }
  render(view())
  const ui = await openReopen()
  await ui.findByText('该员工下月工资已经试算，本期不能重开。')
  expect(ui.queryByRole('button', { name: '登记重开' })).not.toBeInTheDocument()
  expect(ui.getByText('已登记，待核对')).toBeInTheDocument()
  expect(ui.getByRole('button', { name: '取消重开登记' })).toBeDisabled()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('核对时已不在范围或回传了其他员工，均不显示历史及办理按钮', async () => {
  target = { employee_id: 43, detail_id: 22, status: 'eligible', can_register: false,
    revisions: [{ ...pending, original_detail_id: 22 }] }
  render(view())
  const ui = await openReopen()
  await ui.findByText('暂时无法读取工资重开进度，请重试。')
  expect(ui.queryByText(/登记操作人|补充核对病假工资/)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: /登记重开|取消重开登记/ })).not.toBeInTheDocument()
  target = null
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  await ui.findByText('没有找到可办理的原锁定工资。请核对工资明细和办理权限。')
  expect(api.post).toHaveBeenCalledTimes(2)
})

it('回执不明时须重新读取，原请求编号和文本可用于安全重试', async () => {
  render(view())
  const ui = await openReopen()
  const register = await ui.findByRole('button', { name: '登记重开' })
  fireEvent.change(ui.getByLabelText('重开原因'), { target: { value: ` ${pending.reason} ` } })
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_ERROR', message: '合成失败' }))
  fireEvent.click(register)
  await ui.findByText(/暂时无法确认办理结果/)
  expect(ui.queryByText('已登记，待核对')).not.toBeInTheDocument()
  expect(ui.getByLabelText('重开原因')).toHaveValue(` ${pending.reason} `)
  expect(ui.queryByRole('button', { name: /重试登记重开/ })).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  fireEvent.click(await ui.findByRole('button', { name: '重试登记重开' }))
  await ui.findByText('已登记，待核对')
  const calls = vi.mocked(api.post).mock.calls
  expect(calls[1]).toEqual(calls[3])
  expect(calls[1][1]).toEqual({ employee_id: 42, reason: pending.reason, request_key: expect.any(String) })
})

it('响应丢失但登记实际入库时，回读后直接显示已登记结果', async () => {
  render(view())
  const ui = await openReopen()
  const register = await ui.findByRole('button', { name: '登记重开' })
  fireEvent.change(ui.getByLabelText('重开原因'), { target: { value: pending.reason } })
  vi.mocked(api.post).mockImplementationOnce(async () => {
    target = { employee_id: original.employee_id, detail_id: original.id, status: 'eligible',
      can_register: false, revisions: [pending] }
    throw new ApiError(201, { code: 'INCOMPLETE_RESPONSE', message: '合成失败' })
  })
  fireEvent.click(register)
  await ui.findByText(/暂时无法确认办理结果/)
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  await ui.findByText('已登记，待核对')
  expect(ui.queryByRole('button', { name: /^(重试)?登记重开$/ })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(3)
})

it('提交因进度变化被拒后，重新读取并显示当前资格及原明细', async () => {
  render(view())
  const ui = await openReopen()
  const save = await ui.findByRole('button', { name: '登记重开' })
  fireEvent.change(ui.getByLabelText('重开原因'), { target: { value: pending.reason } })
  vi.mocked(api.post).mockRejectedValueOnce(
    new ApiError(409, { code: 'PAYROLL_REOPEN_NEXT_MONTH_STARTED', message: '合成失败' }),
  )
  fireEvent.click(save)
  await ui.findByText('该员工下月工资已经试算，本期不能重开。')
  expect(ui.queryByText('已登记，待核对')).not.toBeInTheDocument()
  target = { employee_id: original.employee_id, detail_id: original.id, status: 'next_month_started',
    can_register: false, revisions: [] }
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(3))
  await ui.findByText('该员工下月工资已经试算，本期不能重开。')
  expect(ui.queryByRole('button', { name: /登记重开/ })).not.toBeInTheDocument()
  expect(screen.getByText(original.final_net_pay)).toBeInTheDocument()
})

it('后续已经采用年度工资时显示实际原因并隐藏重开按钮', async () => {
  target = { employee_id: original.employee_id, detail_id: original.id, status: 'annual_used_later',
    can_register: false, revisions: [] }
  render(view())
  const ui = await openReopen()
  await ui.findByText('后续月份已采用这笔年度工资，请先核对后续发放和余额。')
  expect(ui.queryByRole('button', { name: '登记重开' })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
})
