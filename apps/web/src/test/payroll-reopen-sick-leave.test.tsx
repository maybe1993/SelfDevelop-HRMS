import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { PayrollReopenSickLeaveReview, PayrollReopenTarget, PayrollReopenTrial } from '../api/payroll-reopen'
import type { SickLeaveDraft } from '../api/sick-leave-pay'
import { PayrollReopenReview } from '../components/PayrollReopenReview'
import { RoleAccessProvider } from '../components/RoleAccess'

const period = '2026-12'
const title = '合成员工工资重开'
const date = '2026-12-07'
const reopenPath = '/v1/payroll/tasks/10/reopen'
const trialPath = `${reopenPath}/revisions/7/trial`
const quotePath = `${trialPath}/sick-leave`
const savePath = `${trialPath}/save`
const savedPath = `${trialPath}/saved?employee_id=42`
const reviewLabel = '核对本次病假'
const calculationRef = 'a1'.repeat(32)
const quoteRef = 'b2'.repeat(32)
const user: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:reopen', 'payroll:calculate', 'payroll:sick_leave_assess'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}
const target: PayrollReopenTarget = {
  employee_id: 42, detail_id: 21, status: 'eligible', can_register: false, revisions: [{
    id: 7, original_detail_id: 21, status: 'pending_review', reason: '补充考勤资料',
    operator: '登记操作人', created_at: '2026-12-12T08:04:00Z',
    cancelled_at: null, cancelled_by: null, cancel_reason: null,
  }],
}
const quote: SickLeaveDraft = {
  status: 'pending', quote_ref: quoteRef, reason: null, review: null, result: null,
  days: [{ date, attendance_ref: 'c3'.repeat(32), scheduled_minutes: 480, sick_minutes: 240, duration_mode: 'none' }],
  items: [{ code: 'BASE', name: '固定工资', amount: '1000.00', type: 'income' }],
}
const envelope = { employee_id: 42, original_detail_id: 21, revision_id: 7, period, sick_leave: quote }
const amounts = { gross_pay: '1000.00', tax: '0.00', net_pay: '990.00', si_employee: '10.00', hf_employee: '0.00' }
const trial: PayrollReopenTrial = {
  revision_id: 7, employee_id: 42, original_detail_id: 21, period, status: 'trial_review',
  calculation_ref: calculationRef, saved_trial: null, original: amounts,
  proposed: { ...amounts, gross_pay: '1015.00', net_pay: '1005.00' },
  net_difference: '15.00', later_tax_review_required: false,
  items: [{ name: '病假工资差额', amount: '15.00', item_type: 'income' }],
}
const reviewed: PayrollReopenSickLeaveReview = {
  quote_ref: quoteRef, confirm_no_days: false,
  days: [{ date, attendance_ref: quote.days[0].attendance_ref, duration_mode: 'none',
    duration_days: null, duration_ref: null, already_paid: '0', paid_ref: '核对原工资确未计入', item_codes: [] }],
}
const sickLeaveRequired = () => new ApiError(409, {
  code: 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', message: '本次病假工资待核对。',
})
let quotation: unknown
let trialError: ApiError | null
let saveError: ApiError | null
let saved: PayrollReopenTrial | null

beforeEach(() => {
  quotation = envelope
  trialError = null
  saveError = null
  saved = null
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === savedPath) return saved as never
    throw new Error('出现未声明的读取请求。')
  })
  vi.spyOn(api, 'post').mockImplementation(async url => {
    if (url === `${reopenPath}/preview`) return { items: [target] } as never
    if (url === quotePath) return quotation as never
    if (url === trialPath) {
      if (trialError) throw trialError
      return trial as never
    }
    if (url === savePath) {
      if (saveError) throw saveError
      saved = { ...trial, saved_trial: { id: 15, operator: '保存操作人', created_at: '2026-12-12T10:04:00Z' } }
      return saved as never
    }
    throw new Error('出现未声明的办理请求。')
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function view(actor = user) {
  return <ConfigProvider locale={zhCN}>
    <RoleAccessProvider user={actor} read="payroll:read" permission="payroll:write">
      <PayrollReopenReview taskId={10} employeeId={42} detailId={21} period={period} title={title} close={() => {}} />
    </RoleAccessProvider>
  </ConfigProvider>
}

async function dialog(name: string) {
  const label = await screen.findByText(name, { selector: '.ant-modal-title' })
  const container = label.closest<HTMLElement>('[role="dialog"]')
  if (!container) throw new Error('没有找到试算核对窗口。')
  return within(container)
}

async function openQuote(main: Awaited<ReturnType<typeof dialog>>) {
  fireEvent.click(await main.findByRole('button', { name: reviewLabel }))
  return dialog(reviewLabel)
}

function confirmReview(form: Awaited<ReturnType<typeof dialog>>) {
  fireEvent.change(form.getByLabelText(`${date} 原工资已计入金额（元）`), { target: { value: '0' } })
  fireEvent.change(form.getByLabelText(`${date} 原工资计入情况的依据`), { target: { value: reviewed.days[0].paid_ref } })
  fireEvent.click(form.getByRole('button', { name: '确认并试算' }))
}

it('预览只读取核对资料，手动确认后将同一份核对同时用于试算和保存，读回时无需再次确认', async () => {
  render(view())
  const main = await dialog(title)
  const form = await openQuote(main)
  expect(api.post).toHaveBeenCalledWith(quotePath, { employee_id: 42 })
  expect(api.post).not.toHaveBeenCalledWith(trialPath, expect.anything())
  confirmReview(form)
  await main.findByRole('region', { name: '新版工资试算结果' })
  expect(api.post).toHaveBeenCalledWith(trialPath, { employee_id: 42, sick_leave_review: reviewed })
  fireEvent.click(main.getByRole('button', { name: '保存为修订草稿' }))
  await main.findByText('修订草稿已保存，仍待重新锁定。')
  expect(api.post).toHaveBeenCalledWith(savePath, {
    employee_id: 42, calculation_ref: calculationRef, request_key: expect.any(String), sick_leave_review: reviewed,
  })
  fireEvent.click(main.getByRole('button', { name: '重新读取办理进度' }))
  await main.findByText('修订草稿已保存，仍待重新锁定。')
  expect(vi.mocked(api.post).mock.calls.filter(([url]) => url === quotePath)).toHaveLength(1)
  expect(main.queryByRole('button', { name: '保存为修订草稿' })).not.toBeInTheDocument()
})

it('无须计入的空清单须手动确认', async () => {
  quotation = { ...envelope, sick_leave: { ...quote, days: [] } }
  render(view())
  const main = await dialog(title)
  const form = await openQuote(main)
  const confirm = form.getByRole('button', { name: '确认并试算' })
  expect(confirm).toBeDisabled()
  fireEvent.click(form.getByRole('checkbox', { name: '确认原病假本次无须计入' }))
  expect(confirm).toBeEnabled()
  fireEvent.click(confirm)
  await main.findByRole('region', { name: '新版工资试算结果' })
  expect(api.post).toHaveBeenCalledWith(trialPath, {
    employee_id: 42, sick_leave_review: { quote_ref: quoteRef, days: [], confirm_no_days: true },
  })
})

it('没有病假时保持原试算和保存请求', async () => {
  quotation = { ...envelope, sick_leave: null }
  render(view())
  const main = await dialog(title)
  fireEvent.click(await main.findByRole('button', { name: reviewLabel }))
  await main.findByText('本次无须核对病假，可以直接试算新版工资。')
  fireEvent.click(main.getByRole('button', { name: '试算新版工资' }))
  fireEvent.click(await main.findByRole('button', { name: '保存为修订草稿' }))
  await main.findByText('修订草稿已保存，仍待重新锁定。')
  expect(api.post).toHaveBeenCalledWith(trialPath, { employee_id: 42 })
  expect(api.post).toHaveBeenCalledWith(savePath, {
    employee_id: 42, calculation_ref: calculationRef, request_key: expect.any(String),
  })
})

it('缺少核定权限时不读取病假明细，且试算拒绝只提示交给获授权的薪资专员', async () => {
  trialError = sickLeaveRequired()
  render(view({ ...user, permissions: user.permissions.filter(p => p !== 'payroll:sick_leave_assess') }))
  const main = await dialog(title)
  fireEvent.click(await main.findByRole('button', { name: '试算新版工资' }))
  await main.findByText('本次工资需要由有病假核定权限的薪资专员核对后再试算。')
  expect(main.queryByRole('button', { name: reviewLabel })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalledWith(quotePath, expect.anything())
  expect(screen.queryByLabelText(/原工资已计入金额/)).not.toBeInTheDocument()
})

it('等待读取时撤销核定权限，稍后到达的报价不进入表单', async () => {
  let resolveQuote: (value: unknown) => void = () => {}
  quotation = new Promise(resolve => { resolveQuote = resolve })
  const screenView = render(view())
  const main = await dialog(title)
  fireEvent.click(await main.findByRole('button', { name: reviewLabel }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(quotePath, { employee_id: 42 }))
  screenView.rerender(view({ ...user, permissions: user.permissions.filter(p => p !== 'payroll:sick_leave_assess') }))
  await act(async () => { resolveQuote(envelope) })
  expect(screen.queryByLabelText(/原工资已计入金额/)).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalledWith(trialPath, expect.anything())
})

it('报价员工不符时不展示病假金额或表单', async () => {
  quotation = { ...envelope, employee_id: 99 }
  render(view())
  const main = await dialog(title)
  fireEvent.click(await main.findByRole('button', { name: reviewLabel }))
  await main.findByText('暂时无法核对本次病假，请重新读取病假资料。')
  expect(screen.queryByLabelText(/原工资已计入金额/)).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalledWith(trialPath, expect.anything())
})

it('试算时依据变化，保存必须采用重新核对后得到的新报价', async () => {
  render(view())
  const main = await dialog(title)
  trialError = sickLeaveRequired()
  confirmReview(await openQuote(main))
  await main.findByText('请先核对本次病假，再试算新版工资。')
  expect(main.queryByRole('button', { name: '保存为修订草稿' })).not.toBeInTheDocument()
  trialError = null
  const newRef = 'd4'.repeat(32)
  quotation = { ...envelope, sick_leave: { ...quote, quote_ref: newRef } }
  confirmReview(await openQuote(main))
  fireEvent.click(await main.findByRole('button', { name: '保存为修订草稿' }))
  await main.findByText('修订草稿已保存，仍待重新锁定。')
  expect(api.post).toHaveBeenCalledWith(savePath, expect.objectContaining({
    sick_leave_review: { ...reviewed, quote_ref: newRef },
  }))
})

it('保存时核定依据已变化，移除试算结果并要求重新核对', async () => {
  saveError = sickLeaveRequired()
  render(view())
  const main = await dialog(title)
  confirmReview(await openQuote(main))
  fireEvent.click(await main.findByRole('button', { name: '保存为修订草稿' }))
  await main.findByText('请先核对本次病假，再试算新版工资。')
  expect(main.queryByRole('region', { name: '新版工资试算结果' })).not.toBeInTheDocument()
  expect(main.queryByRole('button', { name: '保存为修订草稿' })).not.toBeInTheDocument()
  expect(main.getByRole('button', { name: reviewLabel })).toBeEnabled()
})

it('重新读取办理进度后丢弃未保存的核对与试算', async () => {
  render(view())
  const main = await dialog(title)
  confirmReview(await openQuote(main))
  await main.findByRole('region', { name: '新版工资试算结果' })
  fireEvent.click(main.getByRole('button', { name: '重新读取办理进度' }))
  await main.findByText('已登记，待核对')
  expect(main.queryByRole('button', { name: '保存为修订草稿' })).not.toBeInTheDocument()
  fireEvent.click(main.getByRole('button', { name: '试算新版工资' }))
  await main.findByRole('region', { name: '新版工资试算结果' })
  expect(vi.mocked(api.post).mock.calls.filter(([url]) => url === trialPath).at(-1)).toEqual([
    trialPath, { employee_id: 42 },
  ])
})
