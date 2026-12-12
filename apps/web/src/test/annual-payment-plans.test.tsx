import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import dayjs from 'dayjs'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { loadAnnualPlans, percentUnits, ratioValue } from '../api/annual-payment-plans'
import AnnualPaymentPlans from '../components/AnnualPaymentPlans'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['payroll:read', 'salary:write'], visible = true): CurrentUser => ({ user_id: 2, username: '合成年度经办', employee_id: 11, roles: ['configured'], permissions,
  field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const history = (employee = 11) => ({ employee_id: employee, year: dayjs().year(), total: 1, configuration_token: 'a'.repeat(64), items: [{ id: 21, employee_id: employee, year: dayjs().year(), version: 1,
  month_ratios: [{ month: 5, ratio: '.25' }, { month: 11, ratio: '.75' }], reason: '合成旧计划', salary_source_changed: false }] })
const priorReviews = [
  { plan_id: 47, version: 2, start: '2026-01-01', end: '2026-03-25', concentrated_total: '41300.00', review_token: 'review-first' },
  { plan_id: 50, version: 3, start: '2026-03-27', end: '2026-08-15', concentrated_total: '52400.00', review_token: 'review-second' },
]
const historyWithPrior = () => ({ ...history(), prior_reviews: priorReviews })
const page = (user = who(), employee = 11) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write" writeField={{ code: 'payroll:view_amount', context: 'payroll' }}>
  <AnnualPaymentPlans employee={employee} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => { vi.spyOn(api, 'get').mockResolvedValue(history() as never); vi.spyOn(api, 'post').mockResolvedValue({ id: 22 } as never) })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('只读账号可回读月份，无保存入口', async () => {
  render(page(who(['payroll:read']))); await screen.findByText('5月：25%；11月：75%')
  expect(screen.queryByRole('button', { name: '另存年度计划' })).not.toBeInTheDocument()
})
it('金额隐藏时即使旧响应含比例和说明也不展示，不允许盲改', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...historyWithPrior(), items: [{ ...history().items[0], prior_confirmed: true }] } as never)
  render(page(who(undefined, false))); await screen.findByText('当前角色的发放比例和配置说明已隐藏。')
  await screen.findByText('与当前档案一致')
  expect(screen.queryByText('合成旧计划')).not.toBeInTheDocument(); expect(screen.queryByText('5月：25%；11月：75%')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '另存年度计划' })).not.toBeInTheDocument()
  expect(screen.queryByText('已复核原计划')).not.toBeInTheDocument()
  expect(screen.queryByText(/41300\.00/)).not.toBeInTheDocument()
})
it('自选月份和比例按新读取凭据保存，不假定季度月份', async () => {
  render(page()); await screen.findByText('合成旧计划')
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '保存新计划' })).toBeEnabled())
  expect(within(dialog).queryByText('复核原任期发放计划')).not.toBeInTheDocument()
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '第1个发放月份' }))
  fireEvent.click(await screen.findByText('8月', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '第1个分配比例' }), { target: { value: '100' } })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '年度计划配置说明' }), { target: { value: '自选八月发清' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(`/v1/hr/employees/11/annual-payment-plans?year=${dayjs().year()}`, {
    expected_configuration_token: 'a'.repeat(64), reason: '自选八月发清', month_ratios: [{ month: 8, ratio: '1.00000000' }], opening_balance: null,
  }))
})
it('比例不足100%时说明原因且不发保存请求', async () => {
  render(page()); await screen.findByText('合成旧计划'); fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '保存新计划' })).toBeEnabled())
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '第1个发放月份' })); fireEvent.click(await screen.findByText('8月', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '第1个分配比例' }), { target: { value: '25' } })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '年度计划配置说明' }), { target: { value: '缺少其余月份' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存新计划' })); await screen.findByText('各月分配比例合计须为100%。')
  expect(api.post).not.toHaveBeenCalled()
})
it('收回显示许可后晚到响应不能恢复旧表单或内容', async () => {
  const view = render(page()); await screen.findByText('合成旧计划')
  let finish!: (value: ReturnType<typeof historyWithPrior>) => void
  vi.mocked(api.get).mockImplementation(async () => await new Promise<ReturnType<typeof historyWithPrior>>(resolve => { finish = resolve }) as never)
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' })); await screen.findByText('正在重新读取年度计划，请稍候…')
  // 新页面的读取单独返回，保留旧页面在等待的那份响应。
  vi.mocked(api.get).mockResolvedValue(history() as never)
  view.rerender(page(who(undefined, false)))
  await act(async () => finish(historyWithPrior()))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(screen.queryByText('合成旧计划')).not.toBeInTheDocument()
  expect(screen.queryByText(/41300\.00/)).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('分页变化时拒绝拼接计划，小数百分比转换不丢精度', async () => {
  vi.mocked(api.get).mockImplementation(async path => ({ ...history(), total: 2,
    configuration_token: path.includes('page=1') ? 'a'.repeat(64) : 'b'.repeat(64), items: history().items }) as never)
  await expect(loadAnnualPlans(11, dayjs().year())).rejects.toThrow('年度计划有变化，请重新读取后核对。')
  expect(ratioValue(percentUnits('0.000001'))).toBe('0.00000001')
  expect(ratioValue(percentUnits('12.345678'))).toBe('0.12345678')
})

async function fillDecemberPlan() {
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '保存新计划' })).toBeEnabled())
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '第1个发放月份' }))
  // 月份列表按可见区域渲染；像实际选月一样滚到末尾，再选择12月。
  fireEvent.scroll(document.querySelector('.rc-virtual-list-holder')!, { target: { scrollTop: 384 } })
  fireEvent.click(await screen.findByText('12月', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '第1个分配比例' }), { target: { value: '100' } })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '年度计划配置说明' }), { target: { value: '核对接续后安排发放' } })
  return dialog
}

it('原任期默认未确认，只勾选部分仍可只保存新计划', async () => {
  vi.mocked(api.get).mockResolvedValue(historyWithPrior() as never)
  render(page())
  await screen.findByText('合成旧计划')
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = within(await fillDecemberPlan())
  expect(dialog.getByText('任期 2026-01-01 至 2026-03-25，原计划第2版')).toBeVisible()
  expect(dialog.getByText('重核后原任期全年集中应发 41300.00 元')).toBeVisible()
  expect(dialog.getByText('可先保存新计划。原计划未全部确认时，暂停合并试算。')).toBeVisible()
  const first = dialog.getByRole('checkbox', { name: /确认沿用原计划第2版的发放月份及比例/ })
  const second = dialog.getByRole('checkbox', { name: /确认沿用原计划第3版的发放月份及比例/ })
  expect(first).not.toBeChecked()
  expect(second).not.toBeChecked()
  fireEvent.click(first)
  fireEvent.click(dialog.getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(`/v1/hr/employees/11/annual-payment-plans?year=${dayjs().year()}`, {
    expected_configuration_token: 'a'.repeat(64), month_ratios: [{ month: 12, ratio: '1.00000000' }],
    reason: '核对接续后安排发放', opening_balance: null,
  }))
})

it('明确勾选全部原计划后按原顺序提交凭据，重新读取保存后的复核状态', async () => {
  vi.mocked(api.get).mockResolvedValueOnce(historyWithPrior() as never).mockResolvedValueOnce(historyWithPrior() as never)
    .mockResolvedValue({ ...history(), items: [{ ...history().items[0], id: 22, version: 4, prior_confirmed: true }] } as never)
  render(page())
  await screen.findByText('合成旧计划')
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = within(await fillDecemberPlan())
  fireEvent.click(dialog.getByRole('checkbox', { name: /确认沿用原计划第3版的发放月份及比例/ }))
  fireEvent.click(dialog.getByRole('checkbox', { name: /确认沿用原计划第2版的发放月份及比例/ }))
  expect(dialog.getByText('保存时将一并确认下列原计划。')).toBeVisible()
  expect(dialog.queryByText('review-first')).not.toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(`/v1/hr/employees/11/annual-payment-plans?year=${dayjs().year()}`, {
    expected_configuration_token: 'a'.repeat(64), month_ratios: [{ month: 12, ratio: '1.00000000' }],
    reason: '核对接续后安排发放', opening_balance: null, prior_review_tokens: ['review-first', 'review-second'],
  }))
  expect(await screen.findByText('已复核原计划')).toBeVisible()
})

it('切换员工时忽略前一员工晚到的原任期计划', async () => {
  const view = render(page())
  await screen.findByText('合成旧计划')
  let finish!: (value: ReturnType<typeof historyWithPrior>) => void
  vi.mocked(api.get).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }) as never)
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  await screen.findByText('正在重新读取年度计划，请稍候…')
  const current = history(12)
  vi.mocked(api.get).mockResolvedValue({ ...current, items: [{ ...current.items[0], reason: '另一员工计划' }] } as never)
  view.rerender(page(who(), 12))
  await screen.findByText('另一员工计划')
  fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = within(await fillDecemberPlan())
  await act(async () => finish(historyWithPrior()))
  expect(dialog.queryByText('复核原任期发放计划')).not.toBeInTheDocument()
  expect(dialog.queryByText(/41300\.00/)).not.toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(`/v1/hr/employees/12/annual-payment-plans?year=${dayjs().year()}`, {
    expected_configuration_token: 'a'.repeat(64), month_ratios: [{ month: 12, ratio: '1.00000000' }],
    reason: '核对接续后安排发放', opening_balance: null,
  }))
})

it('旧工资接续须明确核对已发0，不把空值当成0', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...history(), opening_required: true, legacy_through: '2026-11' } as never)
  render(page()); await screen.findByText('合成旧计划'); fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = await fillDecemberPlan()
  expect(within(dialog).getByRole('switch', { name: '接续旧工资' })).toBeChecked()
  fireEvent.click(within(dialog).getByRole('button', { name: '保存新计划' }))
  await screen.findByText('接续金额请核对到分，没有的项目请明确填写0。'); expect(api.post).not.toHaveBeenCalled()
  expect(within(dialog).getByText('年度发放计划尚未保存')).toBeInTheDocument()
  expect(within(dialog).queryByText('加载失败')).not.toBeInTheDocument()
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '接续已发年度款' }), { target: { value: '0' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
    opening_balance: { through_period: '2026-11', paid_annual: '0.00', pending_deductions: [] },
  })))
})
it('已有采用记录时接续内容只读，另存月份仍保留原来源', async () => {
  const opening = { through_period: '2026-10', paid_annual: '1234.00', pending_deductions: [{ period: '2026-10', category: 'social_insurance', amount: '600.00',
    label: '原垫付社保', tax_treatment: 'contribution_month', source_id: 'original-private-id', order: 0, tax_source_token: 'c'.repeat(64) }] }
  vi.mocked(api.get).mockResolvedValue({ ...history(), opening_locked: true, items: [{ ...history().items[0], opening_balance: opening }] } as never)
  render(page()); await screen.findByText('合成旧计划'); fireEvent.click(screen.getByRole('button', { name: '另存年度计划' }))
  const dialog = await fillDecemberPlan()
  expect(within(dialog).getByRole('spinbutton', { name: '接续已发年度款' })).toBeDisabled()
  expect(screen.queryByText('original-private-id')).not.toBeInTheDocument()
  fireEvent.click(within(dialog).getByRole('button', { name: '保存新计划' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ opening_balance: opening })))
})
