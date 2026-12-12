import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { PayrollReopenLock, PayrollReopenTarget, PayrollReopenTrial } from '../api/payroll-reopen'
import { RoleAccessProvider } from '../components/RoleAccess'
import TaskSalaryReview from '../components/TaskSalaryReview'

const period = '2026-12'
const employee = '普通月薪测试员工'
const title = `${period} ${employee}（S21）工资重开`
const path = '/v1/payroll/tasks/10/reopen'
const trialPath = `${path}/revisions/7/trial`
const savedPath = `${trialPath}/saved?employee_id=42`
const savePath = `${trialPath}/save`
const lockPath = `${trialPath}/lock`
const readLockPath = `${lockPath}?employee_id=42`
const lockButton = '重新锁定工资'
const lockConfirmation = '确认重新锁定这名员工的工资？'
const lockDone = '这名员工的本月工资已重新锁定。'
const unconfirmedLock = '暂时无法确认工资是否重新锁定。请先重新读取办理进度。'
const heading = '新版工资试算结果'
const originalEvidenceHeading = '原工资办理记录'
const saveButton = '保存为修订草稿'
const savedMessage = '修订草稿已保存，仍待重新锁定。'
const calculationRef = '2a'.repeat(32)
const newerNotice = '本次修订草稿已保存，随后又保存了另一份草稿。页面显示最新草稿。'
const user: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:reopen', 'payroll:calculate'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}
const locker = { ...user, permissions: [...user.permissions, 'payroll:lock'] }
const amounts = { gross_pay: '6234.1234', tax: '51.00', net_pay: '6000.0001', si_employee: '150.00', hf_employee: '33.00' }
const receipt: PayrollReopenTrial = {
  revision_id: 7, status: 'trial_review', employee_id: 42, period, original_detail_id: 21,
  original: amounts,
  proposed: { gross_pay: '6102.1234', tax: '32.00', net_pay: '5890.4000', si_employee: '151.00', hf_employee: '34.00' },
  net_difference: '-109.6001', later_tax_review_required: true,
  calculation_ref: calculationRef, saved_trial: null,
  items: [
    { name: '普通月薪', amount: '6102.1234', item_type: 'income' },
    { name: '示例扣款', amount: '-1.12', item_type: 'deduction' },
  ],
}

let target: PayrollReopenTarget
let response: unknown
let saved: PayrollReopenTrial | null
let savedByRequest: Map<string, PayrollReopenTrial>
let draftId: number
let locked: PayrollReopenLock | null

function savedReceipt(candidate: PayrollReopenTrial, id: number, operator = '保存操作人'): PayrollReopenTrial {
  return { ...candidate, saved_trial: { id, operator, created_at: '2026-12-12T10:04:00Z' } }
}

const secondCandidate: PayrollReopenTrial = {
  ...receipt, calculation_ref: '3b'.repeat(32), net_difference: '-120.0001', original_evidence: null,
  proposed: { ...receipt.proposed, net_pay: '5880.0000' },
}

const lockReceipt: PayrollReopenLock = {
  status: 'locked', revision_id: 7, original_detail_id: 21, replacement_detail_id: 55,
  employee_id: 42, period, saved_trial_id: 97, calculation_ref: calculationRef, net_difference: '-109.6001',
  payment_status: 'unconfirmed', locked_by: '锁定操作人', locked_at: '2026-12-12T12:00:00Z',
}

function finishLock(result: PayrollReopenLock) {
  locked = result
  target = { ...target, detail_id: result.replacement_detail_id, can_register: true, revisions: [], previous_locks: [result] }
  return result
}

beforeEach(() => {
  target = { employee_id: 42, detail_id: 21, status: 'eligible', can_register: false, revisions: [{
    id: 7, original_detail_id: 21, status: 'pending_review', reason: '补充考勤资料',
    operator: '登记操作人', created_at: '2026-12-12T08:04:00Z',
    cancelled_at: null, cancelled_by: null, cancel_reason: null,
  }] }
  saved = null
  savedByRequest = new Map()
  draftId = 96
  locked = null
  response = { ...receipt, unrelated_amount: '其他员工工资额', later_month_detail: '后续月隐藏金额' }
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === readLockPath) return locked as never
    if (url === savedPath) return saved as never
    if (url.startsWith(`${savedPath}&`)) {
      const requestKey = new URLSearchParams(url.split('?')[1]).get('request_key')
      return (requestKey ? savedByRequest.get(requestKey) ?? null : null) as never
    }
    if (url === '/v1/payroll/tasks/10/details?page=1&page_size=50') return {
      task_id: 10, total: 1, read_token: 'a'.repeat(64),
      items: [{ id: target.detail_id, employee_id: 42, employee_name: employee, employee_no: 'S21', period, status: 'locked',
        gross_pay: amounts.gross_pay, tax: amounts.tax,
        final_net_pay: locked ? receipt.proposed.net_pay : amounts.net_pay, items: [] }],
    } as never
    throw new Error('出现未声明的读取请求。')
  })
  vi.spyOn(api, 'post').mockImplementation(async (url, body) => {
    if (url === `${path}/preview`) return { items: [target] } as never
    if (url === trialPath) return response as never
    if (url === lockPath) return finishLock(lockReceipt) as never
    if (url === savePath) {
      const { request_key: requestKey } = body as { request_key: string }
      const previous = savedByRequest.get(requestKey)
      if (previous) return previous as never
      saved = savedReceipt(response as PayrollReopenTrial, ++draftId)
      savedByRequest.set(requestKey, saved)
      return saved as never
    }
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
  return openReopenDialog()
}

async function openReopenDialog() {
  fireEvent.click(await screen.findByRole('button', { name: '办理工资重开' }))
  const modalTitle = await screen.findByText(title, { selector: '.ant-modal-title' })
  const dialog = modalTitle.closest<HTMLElement>('[role="dialog"]')
  if (!dialog) throw new Error('缺少工资重开窗口。')
  return within(dialog)
}

it('试算展示两版工资、差额、原工资办理记录和个税后续核对提醒', async () => {
  const originalEvidence = {
    adjustment_count: 0, payslip_issued: true, payslip_acknowledged: false,
    bank_export_count: 0, payment_status: 'unconfirmed',
  }
  response = { ...receipt, unrelated_amount: '其他员工工资额', later_month_detail: '后续月隐藏金额', original_evidence: originalEvidence }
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
  expect(results.getByText('实际付款和原工资调整由薪资专员另行核对。')).toBeInTheDocument()
  const original = within(results.getByRole('region', { name: originalEvidenceHeading }))
  expect(original.getByText('原工资调整：0 笔')).toBeInTheDocument()
  expect(original.getByText('工资条：已发放，员工未确认')).toBeInTheDocument()
  expect(original.getByText('银行代发导出：0 次')).toBeInTheDocument()
  expect(original.getByText('实际付款：待核对')).toBeInTheDocument()
  expect(results.getByText('后续月份的个税也需要核对。')).toBeInTheDocument()
  expect(results.queryByText(/其他员工工资额|后续月隐藏金额/)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: /保存新版|发放工资条|锁定工资/ })).not.toBeInTheDocument()

  response = { ...receipt, original_evidence: { ...originalEvidence, adjustment_count: 2,
    payslip_acknowledged: true, bank_export_count: null } }
  fireEvent.click(ui.getByRole('button', { name: '试算新版工资' }))
  const restricted = within(await ui.findByRole('region', { name: originalEvidenceHeading }))
  expect(restricted.getByText('原工资调整：2 笔')).toBeInTheDocument()
  expect(restricted.getByText('工资条：已发放，员工已确认')).toBeInTheDocument()
  expect(restricted.queryByText(/银行代发导出/)).not.toBeInTheDocument()
  expect(restricted.getByText('实际付款：待核对')).toBeInTheDocument()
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

it('回执不明先读回，凭原试算保存后重新打开可看到服务器草稿', async () => {
  render(page())
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_ERROR', message: '连接中断。' }))
  fireEvent.click(await ui.findByRole('button', { name: saveButton }))
  await ui.findByText('暂时无法确认修订草稿是否保存。请先重新读取办理进度。')
  expect(ui.queryByText(savedMessage)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: saveButton })).not.toBeInTheDocument()
  expect(ui.getByRole('button', { name: '试算新版工资' })).toBeDisabled()
  expect(api.post).toHaveBeenCalledTimes(3)
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))

  const retry = await ui.findByRole('button', { name: saveButton })
  expect(api.post).toHaveBeenCalledTimes(4)
  fireEvent.click(retry)
  await ui.findByText(savedMessage)
  expect(ui.getByText(/保存操作人/)).toBeInTheDocument()
  expect(ui.queryByRole('button', { name: saveButton })).not.toBeInTheDocument()
  const saves = vi.mocked(api.post).mock.calls.filter(([path]) => path === savePath)
  const { request_key: requestKey } = saves[0][1] as { request_key: string }
  expect(requestKey).toMatch(/^[0-9a-f-]{36}$/)
  expect(saves).toEqual([
    [savePath, { employee_id: 42, calculation_ref: calculationRef, request_key: requestKey }],
    [savePath, { employee_id: 42, calculation_ref: calculationRef, request_key: requestKey }],
  ])
  expect(api.get).toHaveBeenCalledWith(`${savedPath}&request_key=${requestKey}`)

  fireEvent.click(ui.getByRole('button', { name: 'Close' }))
  const reopened = await openReopenDialog()
  await reopened.findByText(savedMessage)
  expect(reopened.getByText(receipt.proposed.net_pay)).toBeInTheDocument()
  expect(reopened.queryByRole('region', { name: originalEvidenceHeading })).not.toBeInTheDocument()
  expect(reopened.getByText(/保存操作人/)).toBeInTheDocument()
  expect(reopened.queryByRole('button', { name: saveButton })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.filter(([path]) => path === savedPath)).toHaveLength(4)
})

it('保存因依据已变化被拒绝时清空候选并提示先重新试算', async () => {
  render(page())
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, {
    code: 'PAYROLL_REOPEN_TRIAL_CHANGED', message: '工资依据已变化，请重新试算并核对结果后再保存。',
  }))
  fireEvent.click(await ui.findByRole('button', { name: saveButton }))
  await ui.findByText('工资依据已变化，请重新试算并核对结果后再保存。')
  expect(ui.queryByText(savedMessage)).not.toBeInTheDocument()
  expect(ui.queryByRole('region', { name: heading })).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: saveButton })).not.toBeInTheDocument()
  expect(ui.getByRole('button', { name: '试算新版工资' })).toBeEnabled()
  expect(api.post).toHaveBeenCalledTimes(3)
})

it('回执丢失后按原请求查到已保存，显示随后保存的更新草稿', async () => {
  render(page())
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  vi.mocked(api.post).mockImplementationOnce(async (url, body) => {
    expect(url).toBe(savePath)
    const { request_key: requestKey } = body as { request_key: string }
    savedByRequest.set(requestKey, savedReceipt(receipt, 97))
    saved = savedReceipt(secondCandidate, 98, '后续保存操作人')
    throw new ApiError(0, { code: 'NETWORK_ERROR', message: '连接中断。' })
  })
  fireEvent.click(await ui.findByRole('button', { name: saveButton }))
  await ui.findByText('暂时无法确认修订草稿是否保存。请先重新读取办理进度。')
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))

  await ui.findByText(newerNotice)
  expect(ui.getByText(/后续保存操作人/)).toBeInTheDocument()
  expect(ui.getByText(secondCandidate.proposed.net_pay)).toBeInTheDocument()
  expect(ui.queryByRole('region', { name: originalEvidenceHeading })).not.toBeInTheDocument()
  expect(ui.queryByText(receipt.proposed.net_pay)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: saveButton })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith(`${savedPath}&request_key=${[...savedByRequest.keys()][0]}`)
  expect(vi.mocked(api.post).mock.calls.filter(([url]) => url === savePath)).toHaveLength(1)
})

it('同一试算凭据在另一份草稿之后明确保存时生成新的请求键', async () => {
  render(page())
  const ui = await review()
  for (const candidate of [receipt, secondCandidate, receipt]) {
    response = candidate
    fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
    fireEvent.click(await ui.findByRole('button', { name: saveButton }))
    await ui.findByText(savedMessage)
  }

  const saves = vi.mocked(api.post).mock.calls.filter(([url]) => url === savePath)
    .map(([, body]) => body as { calculation_ref: string; request_key: string })
  expect(saves.map(body => body.calculation_ref)).toEqual([calculationRef, secondCandidate.calculation_ref, calculationRef])
  expect(new Set(saves.map(body => body.request_key)).size).toBe(3)
  expect(savedByRequest.size).toBe(3)
  expect(saved?.saved_trial?.id).toBe(99)
  expect(ui.getByText(receipt.proposed.net_pay)).toBeInTheDocument()
})

async function confirmLock(ui: ReturnType<typeof within>) {
  fireEvent.click(await ui.findByRole('button', { name: lockButton }))
  // 测试环境的多层弹窗共用 test-id，按当前标题定位它所属的确认框。
  const header = await screen.findByText(lockConfirmation, { selector: '.ant-modal-title' })
  const dialog = header.closest<HTMLElement>('[role="dialog"]')
  if (!dialog) throw new Error('缺少重新锁定工资的确认窗口。')
  // 标题会在进场动画开始前插入。等待确认框可见后再检查金额和按钮。
  await waitFor(() => expect(dialog).toBeVisible(), { timeout: 8000 })
  expect(dialog).toHaveAttribute('aria-labelledby', header.id)
  return within(dialog)
}

function lockRequests() {
  return vi.mocked(api.post).mock.calls.filter(([url]) => url === lockPath)
}

it('仅当前已保存草稿可重新锁定，确认后刷新此人明细并展示历史', async () => {
  render(page(locker))
  const ui = await review()
  fireEvent.click(await ui.findByRole('button', { name: '试算新版工资' }))
  await ui.findByRole('region', { name: heading })
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: saveButton }))

  const confirmation = await confirmLock(ui)
  expect(lockRequests()).toHaveLength(0)
  expect(confirmation.getByText(title)).toBeInTheDocument()
  expect(confirmation.getByText(receipt.original.net_pay)).toBeInTheDocument()
  expect(confirmation.getByText(receipt.proposed.net_pay)).toBeInTheDocument()
  expect(confirmation.getByText(receipt.net_difference)).toBeInTheDocument()
  expect(confirmation.getByText(/原工资条保留。薪资专员须另行核对原付款/)).toBeInTheDocument()
  const confirm = confirmation.getByRole('button', { name: '确认重新锁定' })
  fireEvent.click(confirm)
  fireEvent.click(confirm)

  await ui.findByText(lockDone)
  expect(lockRequests()).toEqual([[lockPath, {
    employee_id: 42, saved_trial_id: 97, calculation_ref: calculationRef, request_key: expect.stringMatching(/^[0-9a-f-]{36}$/),
  }]])
  const history = within(ui.getByRole('region', { name: '历次重新锁定记录' }))
  expect(history.getByText(/锁定操作人/)).toBeInTheDocument()
  expect(history.getByText(/-109\.6001 元/)).toBeInTheDocument()
  expect(ui.queryByText(savedMessage)).not.toBeInTheDocument()
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.filter(([url]) => url.includes('/details?'))).toHaveLength(2)

  fireEvent.click(ui.getByRole('button', { name: 'Close' }))
  const reopened = await openReopenDialog()
  expect(await reopened.findByRole('region', { name: '历次重新锁定记录' })).toBeInTheDocument()
  expect(reopened.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  expect(lockRequests()).toHaveLength(1)
})

it.each([
  { account: user, expectedSaved: true },
  { account: { ...locker, permissions: locker.permissions.filter(item => item !== 'payroll:calculate') }, expectedSaved: false },
])('试算授权和锁定权限缺一不可', async ({ account, expectedSaved }) => {
  saved = savedReceipt(receipt, 97)
  render(page(account))
  const ui = await review()
  if (expectedSaved) await ui.findByText(savedMessage)
  else await ui.findByText('已登记，待核对')
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  expect(lockRequests()).toHaveLength(0)
})

it('等待二次确认期间草稿被替换时，重新读取最新草稿后才可确认', async () => {
  saved = savedReceipt(receipt, 97)
  render(page(locker))
  const ui = await review()
  const confirmation = await confirmLock(ui)
  saved = savedReceipt(secondCandidate, 98)
  fireEvent.click(confirmation.getByRole('button', { name: '确认重新锁定' }))
  await ui.findByText('工资重开记录或修订草稿已有变化，请重新读取办理进度。')
  expect(lockRequests()).toHaveLength(0)
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  const nextConfirmation = await confirmLock(ui)
  expect(nextConfirmation.getByText(secondCandidate.proposed.net_pay)).toBeInTheDocument()
  expect(nextConfirmation.queryByText(receipt.proposed.net_pay)).not.toBeInTheDocument()
})

it.each(['回执丢失', '回执错误'])('%s时按原修订查回执，不再次直接提交', async failure => {
  saved = savedReceipt(receipt, 97)
  render(page(locker))
  const ui = await review()
  const confirmation = await confirmLock(ui)
  vi.mocked(api.post).mockImplementationOnce(async url => {
    expect(url).toBe(lockPath)
    finishLock(lockReceipt)
    if (failure === '回执错误') return { ...lockReceipt, saved_trial_id: 98 } as never
    throw new ApiError(0, { code: 'NETWORK_ERROR', message: '连接中断。' })
  })
  fireEvent.click(confirmation.getByRole('button', { name: '确认重新锁定' }))
  await ui.findByText(unconfirmedLock)
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  expect(ui.queryByText(lockDone)).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))

  await ui.findByText(lockDone)
  expect(api.get).toHaveBeenCalledWith(readLockPath)
  expect(lockRequests()).toHaveLength(1)
})

it('回执未查到时须再次确认，重复原请求编号', async () => {
  saved = savedReceipt(receipt, 97)
  render(page(locker))
  const ui = await review()
  const confirmation = await confirmLock(ui)
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_ERROR', message: '连接中断。' }))
  fireEvent.click(confirmation.getByRole('button', { name: '确认重新锁定' }))
  await ui.findByText(unconfirmedLock)
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  const retry = await confirmLock(ui)
  expect(lockRequests()).toHaveLength(1)
  fireEvent.click(retry.getByRole('button', { name: '确认重新锁定' }))
  await ui.findByText(lockDone)
  expect(lockRequests()).toEqual([lockRequests()[0], lockRequests()[0]])
})

it('服务器拒绝旧工资依据后，读回同一草稿还需重新试算', async () => {
  saved = savedReceipt(receipt, 97)
  render(page(locker))
  const ui = await review()
  const confirmation = await confirmLock(ui)
  const reason = '工资资料或最新草稿已变化，请重新试算并核对。'
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, { code: 'PAYROLL_RELOCK_CHANGED', message: reason }))
  fireEvent.click(confirmation.getByRole('button', { name: '确认重新锁定' }))
  await ui.findByText(`${reason} 请先重新读取办理进度。`)
  fireEvent.click(ui.getByRole('button', { name: '重新读取办理进度' }))
  await ui.findByText(savedMessage)
  expect(ui.getByText(reason)).toBeInTheDocument()
  expect(ui.queryByRole('button', { name: lockButton })).not.toBeInTheDocument()
  fireEvent.click(ui.getByRole('button', { name: '试算新版工资' }))
  expect(await ui.findByRole('button', { name: lockButton })).toBeInTheDocument()
  expect(lockRequests()).toHaveLength(1)
})

it('锁定权限收回后立即隐藏原来读到的锁定回执', async () => {
  finishLock(lockReceipt)
  const { rerender } = render(page(locker))
  const ui = await review()
  await ui.findByRole('region', { name: '历次重新锁定记录' })
  expect(ui.getByText(/锁定操作人/)).toBeInTheDocument()
  rerender(page(user))
  expect(screen.queryByRole('region', { name: '历次重新锁定记录' })).not.toBeInTheDocument()
  expect(screen.queryByText(/锁定操作人/)).not.toBeInTheDocument()
  expect(screen.queryByText(/-109\.6001 元/)).not.toBeInTheDocument()
  expect(lockRequests()).toHaveLength(0)
})
