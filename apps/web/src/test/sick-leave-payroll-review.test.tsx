import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { SickLeaveDraft } from '../api/sick-leave-pay'
import { RoleAccessProvider } from '../components/RoleAccess'
import TaskSalaryReview from '../components/TaskSalaryReview'

const detailId = 21
const path = `/v1/payroll/details/${detailId}/sick-leave-review`
const date = '2026-12-01'
const nextDay = '2026-12-02'
const quote: SickLeaveDraft = {
  status: 'pending', quote_ref: 'quote-1', reason: null, review: null, result: null,
  days: [
    { date, attendance_ref: 'shift-1', scheduled_minutes: 480, sick_minutes: 240, duration_mode: 'none' },
    { date: nextDay, attendance_ref: 'shift-2', scheduled_minutes: 480, sick_minutes: 480, duration_mode: 'continuous' },
  ],
  items: [{ code: 'BASE', name: '固定工资', amount: '1000.00', type: 'income' },
    { code: 'TAX', name: '原扣款', amount: '10.00', type: 'deduction' }],
}
const person: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:sick_leave_assess'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}

let draft: SickLeaveDraft
let detailStatus: string

beforeEach(() => {
  draft = quote
  detailStatus = 'draft'
  vi.spyOn(api, 'get').mockImplementation(async () => ({ task_id: 10, total: 1, read_token: 'a'.repeat(64),
    items: [{ id: detailId, employee_no: 'S21', employee_name: '合成测试员工', status: detailStatus, gross_pay: '1000.00',
      tax: '10.00', final_net_pay: '990.00', items: [], sick_leave: draft }],
  }) as never)
  vi.spyOn(api, 'post').mockResolvedValue({ id: 48, version: 1, quote_ref: 'quote-1' } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function view(user = person, status = 'calculated') {
  return <ConfigProvider locale={zhCN}><App>
    <RoleAccessProvider user={user} read="payroll:read" permission="payroll:write">
      <TaskSalaryReview task={{ id: 10, period: '2026-12', status }} />
    </RoleAccessProvider>
  </App></ConfigProvider>
}
async function openReview() {
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
  fireEvent.click(await screen.findByRole('button', { name: '核对病假工资' }))
  return reviewDialog()
}

async function reviewDialog() {
  // The test build gives both Ant Design dialogs the same generated title ID.
  const title = await screen.findByText('合成测试员工的病假工资', { selector: '.ant-modal-title' })
  const dialog = title.closest<HTMLElement>('[role="dialog"]')
  if (!dialog) throw new Error('没有找到这个病假工资窗口。')
  return within(dialog)
}

it('逐日保留考勤引用，明确填写零，并在正数时要求选择原收入项目', async () => {
  render(view())
  const ui = await openReview()
  const save = ui.getByRole('button', { name: '保存病假核对' })
  const zero = ui.getByLabelText(`${date} 原工资已计入金额（元）`)
  expect(zero).toHaveValue('')
  expect(ui.queryByLabelText(`${date} 病假时长（天）`)).not.toBeInTheDocument()
  fireEvent.change(zero, { target: { value: '0' } })
  fireEvent.change(ui.getByLabelText(`${date} 原工资计入情况的依据`), { target: { value: '逐项核对未计入' } })
  fireEvent.change(ui.getByLabelText(`${nextDay} 病假时长（天）`), { target: { value: '1.5' } })
  fireEvent.change(ui.getByLabelText(`${nextDay} 时长核对依据`), { target: { value: '已批准申请及连续休假' } })
  fireEvent.change(ui.getByLabelText(`${nextDay} 原工资已计入金额（元）`), { target: { value: '20.10' } })
  fireEvent.change(ui.getByLabelText(`${nextDay} 原工资计入情况的依据`), { target: { value: '原固定工资明细' } })
  expect(ui.getByLabelText(`${nextDay} 原工资已计入金额（元）`)).toHaveValue('20.10')
  fireEvent.click(save)
  await ui.findByText(`${nextDay}：已计入金额大于 0 时，请选择对应的原收入项目。`)
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.mouseDown(ui.getByRole('combobox', { name: `${nextDay} 原收入项目` }))
  expect(screen.queryByText(/原扣款（TAX/)).not.toBeInTheDocument()
  fireEvent.click(await screen.findByText('固定工资（BASE，1000.00 元）', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(save)
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(path, {
    quote_ref: 'quote-1', expected_version_id: null,
    days: [
      { date, attendance_ref: 'shift-1', duration_mode: 'none', duration_days: null, duration_ref: null,
        already_paid: '0', paid_ref: '逐项核对未计入', item_codes: [] },
      { date: nextDay, attendance_ref: 'shift-2', duration_mode: 'continuous', duration_days: '1.5',
        duration_ref: '已批准申请及连续休假', already_paid: '20.10', paid_ref: '原固定工资明细', item_codes: ['BASE'] },
    ],
  }))
  await screen.findByText('病假核对已保存。请返回算薪页，用原方案、月份和人员重新试算。')
  expect(api.post).toHaveBeenCalledTimes(1)
})

it.each([
  [409, 'PAYROLL_SICK_LEAVE_REVIEW_CHANGED', '核对依据或记录已有变化'],
  [200, 'INCOMPLETE_RESPONSE', '暂时无法确认核对记录是否已保存'],
] as const)('核对依据过期或回执不清时保留输入，须重新读取后再处理', async (status, code, visibleText) => {
  const reviewed = { date, attendance_ref: 'shift-1', duration_mode: 'none' as const, duration_days: null,
    duration_ref: null, already_paid: '0', paid_ref: '原工资未计入', item_codes: [] }
  draft = { ...quote, days: [quote.days[0]], review: { id: 47, days: [reviewed] } }
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(status, { code, message: '合成测试响应' }))
  render(view())
  const ui = await openReview()
  expect(ui.getByLabelText(`${date} 原工资已计入金额（元）`)).toHaveValue('0')
  fireEvent.click(ui.getByRole('button', { name: '保存病假核对' }))
  await ui.findByText(new RegExp(visibleText))
  expect(api.post).toHaveBeenCalledExactlyOnceWith(path, { quote_ref: 'quote-1', expected_version_id: 47, days: [reviewed] })
  expect(ui.queryByRole('button', { name: '保存病假核对' })).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: '重新读取工资明细' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  expect(api.post).toHaveBeenCalledTimes(1)
})

it.each([
  { taskStatus: 'calculated', rowStatus: 'draft', user: { ...person, permissions: ['payroll:read'] } },
  { taskStatus: 'locked', rowStatus: 'draft', user: person },
  { taskStatus: 'calculated', rowStatus: 'locked', user: person },
])('没有核定权限或工资已离开草稿时只显示明细，不提供保存', async ({ taskStatus, rowStatus, user }) => {
  detailStatus = rowStatus
  render(view(user, taskStatus))
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看病假工资' }))
  const ui = await reviewDialog()
  expect(ui.queryByRole('button', { name: '保存病假核对' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('金额隐藏时即使原响应带病假资料，也不展示核对入口', async () => {
  render(view({ ...person, field_visibility: { 'payroll:view_amount': { payroll: 'masked' } } }))
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
  await screen.findByText('合成测试员工')
  expect(screen.queryByRole('button', { name: /查看病假工资|核对病假工资/ })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('缺病假当天有效核定时显示具体原因，请薪资专员补齐后重新试算', async () => {
  const reason = '缺少病假当天适用的工龄和病假工资基数，请由薪资专员核定。'
  draft = { ...quote, reason, can_review: false }
  render(view())
  const ui = await openReview()
  await waitFor(() => expect(ui.getByText(reason)).toBeVisible(), { timeout: 10000 })
  await waitFor(() => expect(ui.getByText('请按上方提示补齐资料，重新试算后再核对病假工资。')).toBeVisible(), { timeout: 10000 })
  expect(ui.queryByRole('button', { name: '保存病假核对' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('锁定后可回看实际采用的核对说明，无法重新保存', async () => {
  const recorded = { date, attendance_ref: 'shift-1', duration_mode: 'none' as const, duration_days: null,
    duration_ref: null, already_paid: '10.00', paid_ref: '原基本工资已计入部分病假工资', item_codes: ['BASE'] }
  draft = { ...quote, status: 'applied', days: [quote.days[0]], review: { id: 48, days: [recorded] },
    result: { target_pay: '25.00', already_paid: '10.00', adjustment: '15.00' } }
  detailStatus = 'locked'
  render(view(person, 'locked'))
  fireEvent.click(screen.getByRole('button', { name: '核对工资明细' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看病假工资' }))
  const ui = await reviewDialog()
  expect(ui.getByText(/原基本工资已计入部分病假工资/)).toBeInTheDocument()
  await waitFor(() => expect(ui.getByText('病假工资应付 25.00 元，原工资已计入 10.00 元，本次差额 15.00 元。')).toBeVisible(), { timeout: 10000 })
  expect(ui.queryByRole('button', { name: '保存病假核对' })).not.toBeInTheDocument()
})
