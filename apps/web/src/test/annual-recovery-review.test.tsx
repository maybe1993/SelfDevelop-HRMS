import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadRecoveries, type RecoveryResult } from '../api/annual-recoveries'
import AnnualRecoveryReview from '../components/AnnualRecoveryReview'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const year = new Date().getFullYear()
const who = (permissions = ['payroll:read', 'payroll:adjust'], visible = true, id = 2): CurrentUser => ({ user_id: id, username: '年度收回合成经办', employee_id: 11,
  roles: ['configured-role'], permissions, field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const candidate = () => ({ employee_id: 11, year, source_id: 'private-wage-source', original_period: `${year}-11`, annual_entitlement: '50.00', annual_paid: '350.00',
  gross_overpayment: '300.00', source_overpayment: '150.00', source_revision: 'b'.repeat(64), already_registered: false })
const result = (): RecoveryResult => ({ employee_id: 11, year, configuration_token: 'a'.repeat(64), amounts_hidden: false, can_manage: true,
  candidates: [{ ...candidate(), source_id: 'private-unregistered-wage', original_period: `${year}-10` }, { ...candidate(), already_registered: true }], latest_locked: `${year}-11`, payroll_integration: false, books: [{ record_id: 31, source_changed: false, state: {
    registration: { ...candidate(), id: 'private-registration', receivable_amount: '70.00', effective_period: `${year}-12`, locked_through: `${year}-11`,
      reason: '合成年度多发核定', verification_basis: '税款、个人缴费已经分别核对' },
    status: 'open', version: 0, events: [], used_by_wages: [], balance: { remaining: '70.00', received: '0.00', payroll_collected: '0.00', cancelled: '0.00' },
  } }] })
const page = (user = who()) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write"
  writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write', 'payroll:adjust'] }}>
  <AnnualRecoveryReview employee={11} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => { vi.spyOn(api, 'get').mockResolvedValue(result() as never); vi.spyOn(api, 'post').mockResolvedValue({ id: 41 } as never) })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function dialog(button: string) {
  fireEvent.click(screen.getByRole('button', { name: button }))
  const box = await screen.findByRole('dialog')
  await waitFor(() => expect(within(box).getByRole('button', { name: '确认保存处理记录' })).toBeEnabled())
  return box
}
function common(box: HTMLElement, month = `${year}-12`) {
  fireEvent.change(within(box).getByRole('textbox', { name: '年度收回处理月份' }), { target: { value: month } })
  fireEvent.keyDown(within(box).getByRole('textbox', { name: '年度收回处理月份' }), { key: 'Enter', code: 'Enter', keyCode: 13 })
  fireEvent.change(within(box).getByRole('textbox', { name: '年度收回处理原因' }), { target: { value: '原税费分别核对后处理' } })
}
it('只读角色核对金额和说明，不显示登记、归还或作废入口', async () => {
  render(page(who(['payroll:read']))); await screen.findByText('税款、个人缴费已经分别核对')
  expect(screen.queryByRole('button', { name: '核定年度需收回款' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '登记年度实际归还' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '作废未采用登记' })).not.toBeInTheDocument()
  expect(screen.queryByText('private-wage-source')).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('金额隐藏时旧响应带完整金额和核对说明，也不展示或盲改', async () => {
  render(page(who(undefined, false))); await screen.findByText('当前角色的年度收回金额和核对说明已隐藏。')
  expect(screen.queryByText('150.00')).not.toBeInTheDocument(); expect(screen.queryByText('70.00')).not.toBeInTheDocument()
  expect(screen.queryByText('税款、个人缴费已经分别核对')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '核定年度需收回款' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('完整核定填写实际金额、依据和月份，不把网页金额当作原多发额', async () => {
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('核定年度需收回款')
  fireEvent.mouseDown(within(box).getByRole('combobox', { name: '年度收回原月份' }))
  fireEvent.click(await screen.findByText(`${year}-10（原多发150.00元）`, { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '60' } })
  fireEvent.change(within(box).getByRole('textbox', { name: '年度金额核对依据' }), { target: { value: '分别核对原税款和个人缴费' } }); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(`/v1/payroll/annual-recoveries/11?year=${year}`, expect.objectContaining({
    source_id: 'private-unregistered-wage', receivable_amount: expect.stringMatching(/^60(\.0+)?$/), effective_period: `${year}-12`, verification_basis: '分别核对原税款和个人缴费', expected_configuration_token: 'a'.repeat(64),
  })))
  expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty('gross_overpayment')
  expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThanOrEqual(2)
})
it('实际归还必须填收款凭据，不能只核定就减少已收金额', async () => {
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('登记年度实际归还')
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '20' } }); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await screen.findByText('请填写处理月份、原因和有效金额；核定需选原月份并填写核对依据，实际归还须填收款凭据。'); expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(within(box).getByRole('textbox', { name: '年度实际归还凭据' }), { target: { value: '已核对收款凭据001' } })
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/events', expect.objectContaining({ action: 'receipt', amount: expect.stringMatching(/^20(\.0+)?$/), reference: '已核对收款凭据001' })))
  expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty('prior_period')
})
it('未采用登记的作废保留原因，金额为零且不填写收款凭据', async () => {
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('作废未采用登记')
  expect(within(box).queryByRole('spinbutton', { name: '年度收回处理金额' })).not.toBeInTheDocument()
  common(box); fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/events', expect.objectContaining({ action: 'cancel', amount: '0.00', reference: '', reason: '原税费分别核对后处理' })))
})
it('已有归还或原来源变化的记录不能使用不合适的入口', async () => {
  const value = result(); value.books[0].state.events = [{ id: 'cash1', action: 'receipt', amount: '20.00', period: `${year}-12`, reason: '已核对归还', reference: '凭据1' }]
  value.books[0].state.version = 1; value.books[0].source_changed = true
  value.books[0].state.balance = { remaining: '50.00', received: '20.00', payroll_collected: '0.00', cancelled: '0.00' }
  vi.mocked(api.get).mockResolvedValue(value as never)
  render(page()); await screen.findByText('原工资或任职依据已变化，继续收款前须重新核对。')
  expect(screen.getByRole('button', { name: '登记年度实际归还' })).toBeDisabled()
  expect(screen.getByRole('button', { name: '作废未采用登记' })).toBeDisabled(); expect(api.post).not.toHaveBeenCalled()
})
it('旧页面保存被拒后禁止重复提交，重开会重新读取', async () => {
  vi.mocked(api.post).mockRejectedValue(new ApiError(409, { code: 'ANNUAL_RECOVERY_CHANGED', message: '年度待收余额已经变化，请重新核对。' }))
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('作废未采用登记'); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' })); await screen.findByText('年度待收余额已经变化，请重新核对。')
  expect(within(box).getByText('年度收回处理记录尚未保存')).toBeInTheDocument()
  expect(within(box).queryByText('加载失败')).not.toBeInTheDocument()
  expect(within(box).getByRole('button', { name: '确认保存处理记录' })).toBeDisabled(); expect(api.post).toHaveBeenCalledTimes(1)
  fireEvent.click(within(box).getByRole('button', { name: /取\s*消/ })); await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  await dialog('作废未采用登记'); expect(api.get).toHaveBeenCalledTimes(3)
})
it.each(['display', 'account'])('等待中的读取在%s变化后不能恢复旧表单', async change => {
  const view = render(page()); await screen.findByText('税款、个人缴费已经分别核对')
  let finish!: (v: RecoveryResult) => void
  vi.mocked(api.get).mockImplementationOnce(async () => await new Promise<RecoveryResult>(resolve => { finish = resolve }) as never)
  fireEvent.click(screen.getByRole('button', { name: '核定年度需收回款' })); await screen.findByText('正在重新核对原工资和剩余待收款，请稍候…')
  view.rerender(page(change === 'display' ? who(undefined, false) : who(['payroll:read'], true, 3)))
  await act(async () => finish(result()))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('原来源或历史缺失时不按空余额继续处理，隐藏响应清除旧金额', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...result(), books: [{ ...result().books[0], state: { ...result().books[0].state, balance: {} } }] } as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('年度收回余额或处理历史未读完整，请重新读取。')
  vi.mocked(api.get).mockResolvedValue({ ...result(), amounts_hidden: true } as never)
  const hidden = await loadRecoveries(11, year)
  expect(hidden.books).toEqual([]); expect(hidden.candidates).toEqual([]); expect(hidden.can_manage).toBe(false)
})
it('年度切换后的旧响应不能替换新年度内容', async () => {
  let finish!: (v: RecoveryResult) => void
  vi.mocked(api.get).mockImplementationOnce(async () => await new Promise<RecoveryResult>(resolve => { finish = resolve }) as never)
  render(page()); const next = { ...result(), year: year - 1, candidates: [], books: [] }
  vi.mocked(api.get).mockResolvedValue(next as never)
  fireEvent.change(screen.getByRole('spinbutton', { name: '年度收回核对年度' }), { target: { value: String(year - 1) } })
  await screen.findByText('所选年度没有可核对的多发月份'); await act(async () => finish(result()))
  expect(screen.queryByText('150.00')).not.toBeInTheDocument(); expect(screen.queryByText('税款、个人缴费已经分别核对')).not.toBeInTheDocument()
})

it('原月份已经登记却误标未登记，或重复核定同一来源时暂停读取', async () => {
  const inconsistent = result(); inconsistent.candidates[1].already_registered = false
  vi.mocked(api.get).mockResolvedValue(inconsistent as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('原年度款的登记情况不一致，请重新读取后核对。')
  const duplicate = result(); duplicate.books.push({ ...duplicate.books[0], record_id: 32 })
  vi.mocked(api.get).mockResolvedValue(duplicate as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('原年度款的登记情况不一致，请重新读取后核对。')
})

it('核定无需收回时允许明确填写0元，仍要求原月份和核对依据', async () => {
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('核定年度需收回款')
  fireEvent.mouseDown(within(box).getByRole('combobox', { name: '年度收回原月份' }))
  fireEvent.click(await screen.findByText(`${year}-10（原多发150.00元）`, { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '0' } })
  fireEvent.change(within(box).getByRole('textbox', { name: '年度金额核对依据' }), { target: { value: '税款及个人缴费分别核对，确认无需收回' } }); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(`/v1/payroll/annual-recoveries/11?year=${year}`, expect.objectContaining({ receivable_amount: expect.stringMatching(/^0(\.0+)?$/), verification_basis: '税款及个人缴费分别核对，确认无需收回' })))
})
it('明确无需收回的记录不标成已经收款，未采用前可作废重核', async () => {
  const value = result(); const state = value.books[0].state
  state.registration.receivable_amount = '0.00'; state.status = 'settled'
  state.balance = { remaining: '0.00', received: '0.00', payroll_collected: '0.00', cancelled: '0.00' }
  vi.mocked(api.get).mockResolvedValue(value as never)
  render(page()); await screen.findByText('核定无需收回')
  expect(screen.getByRole('button', { name: '登记年度实际归还' })).toBeDisabled()
  expect(screen.getByRole('button', { name: '作废未采用登记' })).toBeEnabled()
})

const recheckResult = () => {
  const value = result(), b = value.books[0], { already_registered: _, ...basis } = candidate()
  b.recheck_basis = basis; b.source_changed = true; value.payroll_integration = true
  b.state.version = 1; b.state.events = [{ id: 'receipt', action: 'receipt', amount: '60.00', period: `${year}-12`, reason: '已核对收款', reference: '实际收款凭据' }]
  b.state.balance.received = '60.00'; b.state.balance.remaining = '10.00'
  return value
}
it('来源变化且已收款后可重新核定，先显示待退差额，再保存核定而非伪造工资退款', async () => {
  vi.mocked(api.get).mockResolvedValue(recheckResult() as never)
  render(page()); await screen.findByText('原工资或任职依据已变化，继续收款前须重新核对。')
  const box = await dialog('重新核定收回及待退款')
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '40' } })
  await within(box).findByText('本次核定后待退20.00元，将计入后续未锁定工资；实际退还以工资锁定记录为准。原收款和已锁定工资保留。')
  fireEvent.change(within(box).getByRole('textbox', { name: '年度金额核对依据' }), { target: { value: '补齐原工资资料，分别核对税款和缴费后确认40元' } }); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/recheck', expect.objectContaining({ receivable_amount: '40', verification_basis: '补齐原工资资料，分别核对税款和缴费后确认40元' })))
  const sent = vi.mocked(api.post).mock.calls[0][1]
  expect(sent).not.toHaveProperty('action'); expect(sent).not.toHaveProperty('basis'); expect(sent).not.toHaveProperty('annual_paid')
})
it('重新核定入口服从只读和金额显示设置，旧响应不能恢复入口', async () => {
  vi.mocked(api.get).mockResolvedValue(recheckResult() as never)
  const view = render(page(who(['payroll:read']))); await screen.findByText('税款、个人缴费已经分别核对')
  expect(screen.queryByRole('button', { name: '重新核定收回及待退款' })).not.toBeInTheDocument()
  view.rerender(page(who(undefined, false)))
  await screen.findByText('当前角色的年度收回金额和核对说明已隐藏。')
  expect(screen.queryByRole('button', { name: '重新核定收回及待退款' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('重新核定仍可明确填0元，但缺少税费核对依据不能保存', async () => {
  vi.mocked(api.get).mockResolvedValue(recheckResult() as never)
  render(page()); await screen.findByText('税款、个人缴费已经分别核对'); const box = await dialog('重新核定收回及待退款')
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '0' } }); common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await screen.findByText('请填写处理月份、原因和有效金额；核定需选原月份并填写核对依据，实际归还须填收款凭据。'); expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(within(box).getByRole('textbox', { name: '年度金额核对依据' }), { target: { value: '补齐资料确认无需收回，原收款在以后工资中退还' } })
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/recheck', expect.objectContaining({ receivable_amount: '0' })))
})
it('退款记录缺少重新核定依据或混入其他原工资时暂停读取', async () => {
  const value = recheckResult(); value.books[0].state.format = 'annual-recovery-recheck-v1'
  vi.mocked(api.get).mockResolvedValue(value as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('重新核定或待退金额未读完整，请重新读取。')
  const other = recheckResult(); other.books[0].recheck_basis!.source_id = 'different-wage'
  vi.mocked(api.get).mockResolvedValue(other as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('重新核定或待退金额未读完整，请重新读取。')
})

it('重新核定后同时展示原70元、当前40元、历史已收60元及待退20元，退款工资编号不直接展示', async () => {
  const value = recheckResult(), book = value.books[0], state = book.state
  state.format = 'annual-recovery-recheck-v1'; state.assessment = { ...state.registration, ...book.recheck_basis!, receivable_amount: '40.00', verification_basis: '新核对结果，确认需收回40元' }
  state.status = 'refund_due'; state.version = 2
  state.balance = { ...state.balance, remaining: '0.00', refund_due: '20.00', payroll_refunded: '0.00' }
  state.events.push({ id: 'review', action: 'recheck', amount: '40.00', period: `${year}-12`, reason: '补齐资料重新核对', reference: '新核对结果，确认需收回40元', basis: book.recheck_basis!, locked_through: `${year}-11` })
  book.source_changed = false
  vi.mocked(api.get).mockResolvedValue(value as never)
  const view = render(page()); const tag = await screen.findByText('待退还'), row = tag.closest('tr')!
  for (const amount of ['70.00', '40.00', '60.00', '20.00']) expect(within(row).getByText(amount)).toBeInTheDocument()
  expect(within(row).getByRole('button', { name: '登记年度实际归还' })).toBeDisabled()
  state.status = 'settled'; state.version = 3; state.balance.refund_due = '0.00'; state.balance.payroll_refunded = '20.00'; state.used_by_wages = ['payroll-detail:private']
  state.events.push({ id: 'wage-refund', action: 'payroll_refund', amount: '20.00', period: `${year}-12`, reason: '本期工资退还', reference: 'payroll-detail:private' })
  vi.mocked(api.get).mockResolvedValue(value as never)
  view.unmount(); render(page()); await screen.findByText('工资退还')
  expect(screen.queryByText('payroll-detail:private')).not.toBeInTheDocument()
  expect(screen.getByText('已保留对应工资依据')).toBeInTheDocument()
})

const priorRecovery = () => {
  const value = result(), book = value.books[0]
  book.prior_period = `${year}-11`; book.recheck_basis = null
  value.candidates = []
  value.latest_locked = `${year + 1}-03`; value.payroll_integration = true
  return value
}
const priorRefund = () => {
  const value = priorRecovery(), book = value.books[0], state = book.state
  const { already_registered: _, ...basis } = candidate()
  book.prior_period = `${year + 1}-02`
  state.format = 'annual-recovery-recheck-v1'
  state.assessment = { ...state.registration, receivable_amount: '40.00', verification_basis: '原任期已核定需收40元' }
  state.status = 'refund_due'; state.version = 3
  state.events = [
    { id: 'received', action: 'receipt', amount: '60.00', period: `${year}-12`, reason: '原任期已收款', reference: '旧收款凭据' },
    { id: 'reassessed', action: 'recheck', amount: '40.00', period: `${year}-12`, reason: '原任期重新核定', reference: '原任期已核定需收40元', basis, locked_through: `${year}-11` },
    { id: 'already-refunded', action: 'payroll_refund', amount: '5.00', period: `${year + 1}-01`, reason: '原任期工资已退一部分', reference: 'payroll-detail:prior-private' },
  ]
  state.used_by_wages = ['payroll-detail:prior-private']
  state.balance = { ...state.balance, remaining: '0.00', received: '60.00', payroll_refunded: '5.00', refund_due: '15.00' }
  return value
}

it('原任期的未清余额只提供工资外归还登记，可登记生效月且不受返聘后的工资锁定月份限制', async () => {
  vi.mocked(api.get).mockResolvedValue(priorRecovery() as never)
  render(page()); const row = (await screen.findByText('原任期', { selector: '.ant-tag' })).closest('tr')!
  expect(within(row).getByText(`最后工资月 ${year}-11`, { exact: false })).toBeInTheDocument()
  expect(screen.getByText(/本次任职的年度余额从零开始/)).toBeInTheDocument()
  expect(within(row).queryByRole('button', { name: '作废未采用登记' })).not.toBeInTheDocument()
  expect(within(row).queryByRole('button', { name: '重新核定收回及待退款' })).not.toBeInTheDocument()
  expect(within(row).queryByRole('button', { name: '登记原任期实际退还' })).not.toBeInTheDocument()

  const box = await dialog('登记原任期实际归还')
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '20' } })
  fireEvent.change(within(box).getByRole('textbox', { name: '年度实际归还凭据' }), { target: { value: '原任期工资外收款凭据' } })
  common(box, `${year}-11`)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await within(box).findByText(`处理月份不得早于${year}-12。`)
  expect(api.post).not.toHaveBeenCalled()

  common(box)
  fireEvent.click(within(box).getByRole('button', { name: '确认保存处理记录' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/events', expect.objectContaining({
    action: 'receipt', prior_period: `${year}-11`, effective_period: `${year}-12`, amount: '20', reference: '原任期工资外收款凭据', reason: '原税费分别核对后处理',
  })))
})

it('原任期已多收时只登记已实际退还，需要凭据与月份，刷新后工资外退还和旧工资退还分别显示', async () => {
  const value = priorRefund(), updated = priorRefund(), state = updated.books[0].state
  state.balance.manual_refunded = '10.00'; state.balance.refund_due = '5.00'; state.version++
  state.events.push({ id: 'manual-refund', action: 'prior_refund', amount: '10.00', period: `${year + 1}-01`, reason: '原税费分别核对后处理', reference: '原任期退款凭据' })
  vi.mocked(api.get).mockResolvedValue(value as never).mockResolvedValueOnce(value as never).mockResolvedValueOnce(value as never).mockResolvedValueOnce(updated as never)
  render(page()); await screen.findByText('待退还')
  expect(screen.queryByRole('button', { name: '登记原任期实际归还' })).not.toBeInTheDocument()
  const box = await dialog('登记原任期实际退还')
  fireEvent.change(within(box).getByRole('spinbutton', { name: '年度收回处理金额' }), { target: { value: '10' } })
  common(box)
  const save = within(box).getByRole('button', { name: '确认保存处理记录' })
  fireEvent.click(save)
  await within(box).findByText('请填写处理月份、原因、有效金额和收退款凭据。')
  fireEvent.change(within(box).getByRole('textbox', { name: '原任期实际退还凭据' }), { target: { value: '原任期退款凭据' } })
  fireEvent.click(save)
  await within(box).findByText(`处理月份不得早于${year + 1}-01。`)
  expect(api.post).not.toHaveBeenCalled()

  common(box, `${year + 1}-01`)
  fireEvent.click(save)
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-recoveries/11/31/events', expect.objectContaining({
    action: 'prior_refund', prior_period: `${year + 1}-02`, effective_period: `${year + 1}-01`, amount: '10', reference: '原任期退款凭据', reason: '原税费分别核对后处理',
  })))
  await screen.findByText('工资外实际退还')
  const row = (await screen.findByText('待退还')).closest('tr')!
  const table = within(row.closest('table')!)
  const headings = table.getAllByRole('columnheader').map(cell => cell.textContent)
  const cells = within(row).getAllByRole('cell')
  expect(cells[headings.indexOf('工资已退还（元）')]).toHaveTextContent('5.00')
  expect(cells[headings.indexOf('工资外已退还（元）')]).toHaveTextContent('10.00')
  expect(cells[headings.indexOf('剩余待退（元）')]).toHaveTextContent('5.00')
  expect(screen.getByText('原任期退款凭据')).toBeInTheDocument()
  expect(screen.queryByText('payroll-detail:prior-private')).not.toBeInTheDocument()
})

it.each(['只读', '金额隐藏', '接口拒绝经办'])('原任期收退入口服从%s权限', async role => {
  const value = priorRefund(), open = priorRecovery().books[0]
  value.books.push({ ...open, record_id: 32, state: { ...open.state, registration: { ...open.state.registration, source_id: 'other-prior-source' } } })
  value.can_manage = role !== '接口拒绝经办'
  vi.mocked(api.get).mockResolvedValue(value as never)
  render(page(role === '只读' ? who(['payroll:read']) : who(undefined, role !== '金额隐藏')))
  if (role === '金额隐藏') {
    await screen.findByText('当前角色的年度收回金额和核对说明已隐藏。')
    expect(screen.queryByText('原任期退款凭据')).not.toBeInTheDocument()
    expect(screen.queryByText('旧收款凭据')).not.toBeInTheDocument()
  } else {
    await screen.findByText('旧收款凭据')
  }
  for (const name of ['登记原任期实际归还', '登记原任期实际退还']) {
    if (role === '接口拒绝经办') expect(screen.getByRole('button', { name })).toBeDisabled()
    else expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
  }
  expect(api.post).not.toHaveBeenCalled()
})

it('打开归还时任期已改变，必须关闭旧表单后重新读取', async () => {
  vi.mocked(api.get).mockResolvedValue(priorRecovery() as never).mockResolvedValueOnce(result() as never)
  render(page()); fireEvent.click(await screen.findByRole('button', { name: '登记年度实际归还' }))
  const box = await screen.findByRole('dialog')
  await within(box).findByText('原登记或余额已经变化，请关闭后重新核对。')
  expect(within(box).getByRole('button', { name: '确认保存处理记录' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})

it('原任期标记或工资外退还余额缺失时暂停读取', async () => {
  const value = priorRefund(), book = value.books[0]
  book.prior_period = `${year}-13`
  vi.mocked(api.get).mockResolvedValue(value as never)
  await expect(loadRecoveries(11, year)).rejects.toThrow('原任期或工资外退还记录未读完整，请重新读取。')
  book.prior_period = `${year}-11`; book.state.balance.manual_refunded = '1.00'
  await expect(loadRecoveries(11, year)).rejects.toThrow('原任期或工资外退还记录未读完整，请重新读取。')
})
