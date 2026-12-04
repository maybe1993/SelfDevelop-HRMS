import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { RoleAccessProvider } from '../components/RoleAccess'
import TaskSalaryReview from '../components/TaskSalaryReview'
configure({ asyncUtilTimeout: 90000 })
const who = (visible = true): CurrentUser => ({ user_id: 2, username: '合成只读经办', employee_id: 11, roles: ['configured'], permissions: ['payroll:read'],
  field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const task = { id: 10, period: '2026-12' }
const row = (id = 21) => ({ id, employee_no: `S${id}`, employee_name: `合成人员${id}`, gross_pay: '20000.00', tax: '264.00', final_net_pay: '18536.00',
  items: [{ name: '年度集中发放', amount: '20000.00', item_type: 'income' }], annual_explanation: { period: '2026-12', concentrated_amount: '20000.00',
    regular_monthly_base: '0.00', daily_monthly_base: '10000.00', applied_total: '1200.00', carry_total: '0.00', message: '保留本次扣回说明',
    applied: [{ source: { period: '2026-11', category: 'social_insurance', label: '十一月公司垫付个人社保', amount: '500.00', tax_source_token: 'private-token-never-display' }, applied: '500.00' }], outstanding: [] } })
const result = () => ({ task_id: 10, total: 1, read_token: 'a'.repeat(64), items: [row()] })
const page = (user = who(), status = 'calculated') => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="payroll:write" writeField={{ code: 'payroll:view_amount', context: 'payroll' }}>
  <TaskSalaryReview task={{...task,status}} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => { vi.spyOn(api, 'get').mockResolvedValue(result() as never) })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function open() { fireEvent.click(screen.getByRole('button', { name: '核对工资明细' })); await screen.findByText('合成人员21') }
it('只有查看权限也能核对实发和年度扣回，不出现写入入口或内部来源编号', async () => {
  render(page()); await open(); expect(screen.getByText('18536.00')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /展开行|Expand row/ }))
  await screen.findByText('年度发放与待扣款说明'); expect(screen.getByText('这份工资明细的考勤起止日期待核对。')).toBeInTheDocument(); expect(screen.getByText('十一月公司垫付个人社保')).toBeInTheDocument()
  expect(screen.queryByText('private-token-never-display')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '锁定' })).not.toBeInTheDocument()
})
it('显示许可隐藏时不渲染旧响应的金额和扣回说明', async () => {
  render(page(who(false))); await open()
  expect(screen.queryByText('18536.00')).not.toBeInTheDocument(); expect(screen.queryByText('264.00')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /展开行|Expand row/ }))
  await screen.findByText('年度金额和扣回说明已隐藏。')
  expect(screen.queryByText('十一月公司垫付个人社保')).not.toBeInTheDocument(); expect(screen.queryByText('20000.00')).not.toBeInTheDocument()
})
it('收回显示许可后晚到的明细不能恢复旧弹窗', async () => {
  let finish!: (value: ReturnType<typeof result>) => void
  vi.mocked(api.get).mockImplementation(async () => await new Promise<ReturnType<typeof result>>(resolve => { finish = resolve }) as never)
  const view = render(page()); fireEvent.click(screen.getByRole('button', { name: '核对工资明细' })); await screen.findByRole('dialog')
  view.rerender(page(who(false))); await act(async () => finish(result()))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.queryByText('18536.00')).not.toBeInTheDocument()
})
it('后续页结果变化时清空旧金额并要求重新核对', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('page=1&')
    ? { ...result(), total: 51, items: Array.from({ length: 50 }, (_, i) => row(i + 21)) } as never
    : { ...result(), total: 51, read_token: 'b'.repeat(64), items: [row(71)] } as never)
  render(page()); await open(); fireEvent.click(screen.getByTitle('2'))
  await screen.findByText('试算结果已有变化或未读完整，请重新打开核对。')
  expect(screen.queryByText('合成人员21')).not.toBeInTheDocument()
})

it('大批工资保留每页和展开明细，并可用键盘在当前页滚动', async () => {
  const entries = Array.from({ length: 50 }, (_, index) => row(index + 21))
  entries[0].items = Array.from({ length: 100 }, (_, index) => ({
    name: `演示工资项 ${index + 1}`, amount: '1.00', item_type: 'income',
  }))
  vi.mocked(api.get).mockImplementation(async path => path.includes('page=1&')
    ? { ...result(), total: 51, items: entries } as never
    : { ...result(), total: 51, items: [row(71)] } as never)
  render(page())
  await open()
  const region = screen.getByRole('region', { name: '工资明细滚动区' })
  expect(screen.queryByText('合成人员70')).not.toBeInTheDocument()
  fireEvent.click(within(region).getAllByRole('button', { name: /展开行|Expand row/ })[0])
  expect(await screen.findByText('十一月公司垫付个人社保')).toBeInTheDocument()
  const items = screen.getByRole('region', { name: '合成人员21工资项目滚动区' })
  expect(within(items).getByText('演示工资项 1')).toBeInTheDocument()
  expect(within(items).queryByText('演示工资项 100')).not.toBeInTheDocument()
  const itemsScroller = items.querySelector<HTMLElement>('.ant-table-tbody-virtual-holder')!
  Object.defineProperty(itemsScroller, 'clientHeight', { value: 320 })
  items.focus()
  fireEvent.keyDown(items, { key: 'End' })
  await waitFor(() => expect(itemsScroller.scrollTop).toBeGreaterThan(0))
  fireEvent.scroll(itemsScroller)
  expect(await within(items).findByText('演示工资项 100')).toBeInTheDocument()
  fireEvent.click(within(region).getByRole('button', { name: /折叠行|收起行|关闭行|Collapse row/ }))

  const scroller = region.querySelector<HTMLElement>('.ant-table-tbody-virtual-holder')!
  Object.defineProperty(scroller, 'clientHeight', { value: 435 })
  region.focus()
  expect(region).toHaveFocus()
  fireEvent.keyDown(region, { key: 'End' })
  await waitFor(() => expect(scroller.scrollTop).toBeGreaterThan(0))
  fireEvent.scroll(scroller)
  expect(await screen.findByText('合成人员70')).toBeInTheDocument()
  expect(screen.queryByText('合成人员21')).not.toBeInTheDocument()
  fireEvent.keyDown(region, { key: 'Home' })
  await waitFor(() => expect(scroller.scrollTop).toBe(0))
  fireEvent.scroll(scroller)
  expect(await screen.findByText('合成人员21')).toBeInTheDocument()

  fireEvent.click(screen.getByTitle('2'))
  expect(await screen.findByText('合成人员71')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '工资明细滚动区' })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenLastCalledWith('/v1/payroll/tasks/10/details?page=2&page_size=50')
}, 120000)

it.each([true, false])('薪资专员只在工资金额可见时查看月内分段说明 %s', async visible => {
  vi.mocked(api.get).mockResolvedValue({ ...result(), items: [{ ...row(), attendance_period: {start_date: '2026-11-21', end_date: '2026-12-20'}, salary_rate_explanation: {
    segments: [{ start: '2026-12-01', end: '2026-12-15', monthly: '6400.00', workdays: 10 },
      { start: '2026-12-16', end: '2026-12-31', monthly: '6800.00', workdays: 10 }], workdays: 20, weighted_monthly: '6600.00', attendance_proration: 'by_effective_date',
  } }] } as never)
  render(page(who(visible))); await open()
  fireEvent.click(screen.getByRole('button', { name: /展开行|Expand row/ }))
  await screen.findByText(visible ? '年度发放与待扣款说明' : '年度金额和扣回说明已隐藏。')
  expect(screen.getByText('本次工资采用的考勤日期为 2026-11-21 至 2026-12-20。')).toBeInTheDocument()
  if (visible) {
    expect(screen.getByText('本期月薪分段计算')).toBeInTheDocument()
    expect(screen.getByText(/折算月薪为 6600.00 元/)).toBeInTheDocument()
    expect(screen.getByText(/缺勤按当天生效的工资标准折算/)).toBeInTheDocument()
    expect(screen.getByText('6400.00')).toBeInTheDocument()
  } else {
    expect(screen.queryByText(/缺勤按当天生效的工资标准折算/)).not.toBeInTheDocument()
    expect(screen.queryByText('6400.00')).not.toBeInTheDocument()
    expect(screen.queryByText('本期月薪分段计算')).not.toBeInTheDocument()
  }
})

it.each([
  { visible: true, status: 'calculated', expected: '本人的公积金依据已变化，请重新试算。' },
  { visible: false, status: 'calculated', expected: '工资依据有变化，请由可查看金额的薪资专员核对后重新试算。' },
  { visible: true, status: 'locked', expected: null },
])('工资明细仅提示当前员工需重算的缴费 $status $visible', async ({ visible, status, expected }) => {
  const reason = '本人的公积金依据已变化，请重新试算。'
  vi.mocked(api.get).mockResolvedValue({ ...result(), items: [{ ...row(), insurance_needs_refresh: true, insurance_message: reason }] } as never)
  render(page(who(visible), status)); await open()
  fireEvent.click(screen.getByRole('button', { name: /展开行|Expand row/ }))
  await screen.findByText(visible ? '年度发放与待扣款说明' : '年度金额和扣回说明已隐藏。')
  if (expected) await waitFor(() => expect(screen.getByText(expected)).toBeVisible())
  if (!visible || status === 'locked') expect(screen.queryByText(reason)).not.toBeInTheDocument()
})

const issuer = (visible = true) => ({ ...who(visible), permissions: ['payroll:read', 'payroll:issue_payslip'] })
function mockTwoSlips() {
  let issued = false
  vi.mocked(api.get).mockImplementation(async () => ({
    ...result(), total: 2, read_token: (issued ? 'b' : 'a').repeat(64),
    items: [{ ...row(21), payslip_issued: issued }, { ...row(22), payslip_issued: false }],
  }) as never)
  return () => { issued = true }
}

function issueConfirmation() {
  return screen.queryAllByRole('dialog').find(dialog => within(dialog).queryByText('确认发放此人工资条？'))
}
async function openIssueConfirmation() {
  const dialog = await waitFor(() => {
    const current = issueConfirmation()
    if (!current) throw new Error('还没有显示所选员工的发放确认窗口')
    return current
  })
  return within(dialog)
}

it.each([false, true])('逐人发放显示姓名工号和工资月份，回读实际状态，另一人工资条仍可发放。此前已发 %s', async already => {
  const markIssued = mockTwoSlips()
  const post = vi.spyOn(api, 'post').mockImplementation(async () => {
    markIssued()
    return { already_issued: already, message: already ? '这张工资条此前已经发放。' : '已向选定员工发放工资条。' } as never
  })
  render(page(issuer(), 'locked')); await open()
  const first = () => within(screen.getByRole('row', { name: /合成人员21/ }))
  const second = () => within(screen.getByRole('row', { name: /合成人员22/ }))
  fireEvent.click(first().getByRole('button', { name: '发放此人工资条' }))
  const confirmation = await openIssueConfirmation()
  await waitFor(() => expect(confirmation.getByText(/只向合成人员21（S21）发放 2026-12/)).toBeVisible())
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(confirmation.getByRole('button', { name: '确认发放' }))
  await screen.findByText(already ? '这张工资条此前已经发放。' : '已向选定员工发放工资条。')
  await waitFor(() => expect(first().getByText('已发放')).toBeVisible())
  expect(second().getByRole('button', { name: '发放此人工资条' })).toBeVisible()
  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledWith('/v1/payroll/details/21/payslip')
  expect(api.get).toHaveBeenCalledTimes(2)
})

it.each([
  { user: who(), status: 'locked' }, { user: issuer(false), status: 'locked' }, { user: issuer(), status: 'calculated' },
])('可见工资金额、发放权限和工资锁定三个条件同时满足才显示逐人发放', async ({user, status}) => {
  mockTwoSlips(); render(page(user, status)); await open()
  expect(screen.queryByRole('button', { name: '发放此人工资条' })).not.toBeInTheDocument()
})

it('取消逐人发放或在确认前收回权限时不会发出工资条', async () => {
  mockTwoSlips()
  const post = vi.spyOn(api, 'post')
  const view = render(page(issuer(), 'locked')); await open()
  const select = () => fireEvent.click(within(screen.getByRole('row', { name: /合成人员21/ })).getByRole('button', { name: '发放此人工资条' }))
  select()
  fireEvent.click((await openIssueConfirmation()).getByRole('button',{name:/取\s*消/}))
  await waitFor(() => expect(issueConfirmation() ?? null).not.toBeInTheDocument())
  select()
  await openIssueConfirmation()
  view.rerender(page(who(), 'locked'))
  await waitFor(() => expect(issueConfirmation() ?? null).not.toBeInTheDocument())
  expect(post).not.toHaveBeenCalled()
})
