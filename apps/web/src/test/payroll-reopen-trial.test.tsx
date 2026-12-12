import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { PayrollReopenTarget, PayrollReopenTrial } from '../api/payroll-reopen'
import { RoleAccessProvider } from '../components/RoleAccess'
import TaskSalaryReview from '../components/TaskSalaryReview'

const period = '2026-12'
const employee = '普通月薪测试员工'
const title = `${period} ${employee}（S21）工资重开`
const path = '/v1/payroll/tasks/10/reopen'
const trialPath = `${path}/revisions/7/trial`
const heading = '新版工资试算结果'
const user: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:reopen', 'payroll:calculate'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}
const amounts = { gross_pay: '6234.1234', tax: '51.00', net_pay: '6000.0001', si_employee: '150.00', hf_employee: '33.00' }
const receipt: PayrollReopenTrial = {
  revision_id: 7, status: 'trial_review', employee_id: 42, period, original_detail_id: 21,
  original: amounts,
  proposed: { gross_pay: '6102.1234', tax: '32.00', net_pay: '5890.4000', si_employee: '151.00', hf_employee: '34.00' },
  net_difference: '-109.6001', later_tax_review_required: true,
  items: [
    { name: '普通月薪', amount: '6102.1234', item_type: 'income' },
    { name: '示例扣款', amount: '-1.12', item_type: 'deduction' },
  ],
}

let target: PayrollReopenTarget
let response: unknown

beforeEach(() => {
  target = { employee_id: 42, detail_id: 21, status: 'eligible', can_register: false, revisions: [{
    id: 7, original_detail_id: 21, status: 'pending_review', reason: '补充考勤资料',
    operator: '登记操作人', created_at: '2026-12-12T08:04:00Z',
    cancelled_at: null, cancelled_by: null, cancel_reason: null,
  }] }
  response = { ...receipt, unrelated_amount: '其他员工工资额', later_month_detail: '后续月隐藏金额' }
  vi.spyOn(api, 'get').mockResolvedValue({
    task_id: 10, total: 1, read_token: 'a'.repeat(64),
    items: [{ id: 21, employee_id: 42, employee_name: employee, employee_no: 'S21', period, status: 'locked',
      gross_pay: amounts.gross_pay, tax: amounts.tax, final_net_pay: amounts.net_pay, items: [] }],
  } as never)
  vi.spyOn(api, 'post').mockImplementation(async (url) => {
    if (url === `${path}/preview`) return { items: [target] } as never
    if (url === trialPath) return response as never
    throw new Error('出现未声明的办理请求。')
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function page(access = user) {
  return <ConfigProvider locale={zhCN}>
    <RoleAccessProvider user={access} read="payroll:read" permission="payroll:write">
      <TaskSalaryReview task={{ id: 10, period, status: 'locked' }} />
    </RoleAccessProvider>
  </ConfigProvider>
}

async function review() {
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
  fireEvent.click(await screen.findByRole('button', { name: '办理工资重开' }))
  const modalTitle = await screen.findByText(title, { selector: '.ant-modal-title' })
  const dialog = modalTitle.closest<HTMLElement>('[role="dialog"]')
  if (!dialog) throw new Error('缺少工资重开窗口。')
  return within(dialog)
}

it('试算只提交员工编号，逐项展示两版工资、差额和个税后续核对提醒', async () => {
  render(page())
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  const results = within(await ui.findByRole('region', { name: heading }))
  expect(api.post).toHaveBeenNthCalledWith(1, `${path}/preview`, { employee_ids: [42] })
  expect(api.post).toHaveBeenNthCalledWith(2, trialPath, { employee_id: 42 })
  expect(api.post).toHaveBeenCalledTimes(2)
  expect(results.getByText('6234.1234')).toBeInTheDocument()
  expect(results.getByText('51.00')).toBeInTheDocument()
  expect(results.getByText('32.00')).toBeInTheDocument()
  expect(results.getByText('6000.0001')).toBeInTheDocument()
  expect(results.getByText('5890.4000')).toBeInTheDocument()
  expect(results.getByText('两版工资的实发差额')).toBeInTheDocument()
  expect(results.getByText(/-109\.6001 元/)).toBeInTheDocument()
  expect(results.getByText('普通月薪')).toBeInTheDocument()
  expect(results.getByText('扣款')).toBeInTheDocument()
  expect(results.getByText('本次试算仅供核对，未保存、未发放。')).toBeInTheDocument()
  expect(results.getByText('已付款和调整记录由薪资专员另行核对。')).toBeInTheDocument()
  expect(results.getByText('后续月份的个税也需要核对。')).toBeInTheDocument()
  expect(results.queryByText(/其他员工工资额|后续月隐藏金额/)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: /保存新版|发放工资条|锁定工资/ })).not.toBeInTheDocument()
})

it.each([
  { label: '缺算薪授权', permissions: ['payroll:read', 'payroll:reopen'], register: false, later: false },
  { label: '尚未登记', permissions: user.permissions, register: true, later: false },
  { label: '下月已试算', permissions: user.permissions, register: false, later: true },
])('$label 时不显示新版试算按钮', async ({ permissions, register, later }) => {
  if (register) target = { ...target, can_register: true, revisions: [] }
  if (later) target = { ...target, status: 'next_month_started' }
  render(page({ ...user, permissions }))
  const ui = await review()
  if (register) await ui.findByRole('button', { name: '登记重开' })
  else await ui.findByText('已登记，待核对')
  expect(ui.queryByRole('button', { name: '试算新版工资' })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it.each([
  { label: '不同修订', difference: { revision_id: 8 } },
  { label: '不同员工', difference: { employee_id: 43 } },
  { label: '不同月份', difference: { period: '2026-11' } },
  { label: '不同原明细', difference: { original_detail_id: 22 } },
  { label: '伪造金额', difference: { proposed: { ...receipt.proposed, net_pay: '***' } } },
  { label: '差额与两版实发不一致', difference: { net_difference: '-109.6000' } },
])('$label 不显示金额', async ({ difference }) => {
  response = { ...receipt, ...difference }
  render(page())
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  await ui.findByText('未收到可核对的完整试算结果，请重新读取办理进度。')
  expect(ui.queryByRole('region', { name: heading })).not.toBeInTheDocument()
  expect(ui.queryByText(receipt.proposed.net_pay)).not.toBeInTheDocument()
  expect(ui.getByRole('button', { name: '重新读取办理进度' })).toBeInTheDocument()
})

it('重新试算发现资料变化时清空旧结果并显示服务器拒绝原因', async () => {
  render(page())
  const ui = await review()
  const button = await ui.findByRole('button', { name: '试算新版工资' })
  fireEvent.click(button)
  await ui.findByRole('region', { name: heading })

  const reason = '本次工资需单独核对年度款、病假、计件或综合工时来源。'
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, { code: 'PAYROLL_REOPEN_TRIAL_REVIEW', message: reason }))
  fireEvent.click(button)
  await ui.findByText(reason)
  expect(ui.queryByRole('region', { name: heading })).not.toBeInTheDocument()
  expect(ui.queryByText(receipt.proposed.net_pay)).not.toBeInTheDocument()
  expect(ui.getByRole('button', { name: '重新读取办理进度' })).toBeInTheDocument()
})

it('服务器拒绝权限后隐藏旧金额和待核对记录', async () => {
  render(page())
  const ui = await review()
  const button = await ui.findByRole('button', { name: '试算新版工资' })
  fireEvent.click(button)
  await ui.findByRole('region', { name: heading })

  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(403, { code: 'FORBIDDEN', message: '当前无权试算。' }))
  fireEvent.click(button)
  await ui.findByText('没有找到可办理的原锁定工资。请核对工资明细和办理权限。')
  expect(ui.queryByRole('region', { name: heading })).not.toBeInTheDocument()
  expect(ui.queryByText(/登记操作人/)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: '试算新版工资' })).not.toBeInTheDocument()
})

it('收回算薪权限时隐藏结果，并忽略稍后返回的旧账号结果', async () => {
  const view = render(page())
  const ui = await review()
  const button = await ui.findByRole('button', { name: '试算新版工资' })
  fireEvent.click(button)
  await ui.findByRole('region', { name: heading })
  let completeTrial: (value: PayrollReopenTrial) => void = () => { throw new Error('试算请求尚未发出。') }
  vi.mocked(api.post).mockImplementationOnce(() => new Promise(resolve => {
    completeTrial = value => resolve(value as never)
  }))
  fireEvent.click(button)
  view.rerender(page({ ...user, permissions: ['payroll:read', 'payroll:reopen'] }))
  await act(async () => completeTrial(receipt))
  expect(screen.queryByRole('region', { name: heading })).not.toBeInTheDocument()
  expect(screen.queryByText(receipt.proposed.net_pay)).not.toBeInTheDocument()
  const updated = await review()
  await updated.findByText('已登记，待核对')
  expect(updated.queryByRole('button', { name: '试算新版工资' })).not.toBeInTheDocument()
})
