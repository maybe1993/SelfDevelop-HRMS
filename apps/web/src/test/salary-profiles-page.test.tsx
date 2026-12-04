import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadSalaryHistory } from '../api/salary-profiles'
import SalaryProfilesPage from '../pages/SalaryProfilesPage'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['payroll:read', 'salary:write'], visible = true, id = 2): CurrentUser => ({
  user_id: id, username: '合成薪资经办', employee_id: 11, roles: ['configured'], permissions,
  field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {},
})
const token = 'a'.repeat(64)
const row = { id: 21, employee_id: 11, effective_from: '2026-11-01', monthly_salary: null, annual_salary: '120000.00',
  annual_payout_mode: 'bimonthly', monthly_payout_ratio: '0.0000', currency: 'CNY', status: 'active' }
const history = () => ({ employee_id: 11, total: 1, configuration_token: token, items: [{ ...row }] })
const page = (user: CurrentUser | null = who()) => <ConfigProvider locale={zhCN}><App><SalaryProfilesPage user={user} /></App></ConfigProvider>
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/salary-profiles')) return { total: 1, items: [{ id: 11, employee_no: 'S11', name: '合成员工' }] } as never
    if (path.includes('/salary-profiles?')) return history() as never
    throw new Error('Unexpected path ' + path)
  })
  vi.spyOn(api, 'put').mockResolvedValue({ message: '已保存' } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function ready(user = who()) {
  const view = render(page(user))
  await waitFor(() => expect(screen.getByRole('combobox', { name: '选择员工' })).not.toBeDisabled())
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择员工' }))
  fireEvent.click(await screen.findByText('合成员工（S11）', { selector: '.ant-select-item-option-content' }))
  await screen.findByText('2026-11-01')
  return view
}
it.each([null, who([]), who(['salary:write'])])('没有查看薪资权限时不读取资料：%s', user => {
  render(page(user)); expect(screen.getByTestId('forbidden-state')).toBeInTheDocument(); expect(api.get).not.toHaveBeenCalled()
})
it('只读账号能看历史，不显示新增或复制入口', async () => {
  await ready(who(['payroll:read'])); expect(screen.getByText('120000.00')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增薪资档案' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '复制为新档案' })).not.toBeInTheDocument(); expect(api.put).not.toHaveBeenCalled()
})
it('只维护收款资料的薪资专员从薪资档案选人后可以保存收款资料', async () => {
  const base = vi.mocked(api.get).getMockImplementation()!
  vi.mocked(api.get).mockImplementation(path => path === '/v1/payroll/bank-accounts/11'
    ? Promise.resolve({account:{version_id:3, holder:'合成户名', last_four:'5234'}} as never) : base(path))
  const clerk = {...who(['payroll:read','payroll:bank_account_manage'], false),
    field_visibility:{'employee:view_bank':{payroll:'visible' as const}}}
  await ready(clerk)
  expect(screen.queryByText('120000.00')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'新增薪资档案'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', {name:'工资收款资料'}))
  await screen.findByText(/尾号为 5234/)
  const dialog = within(screen.getByRole('dialog'))
  fireEvent.change(dialog.getByLabelText('收款账号'), {target:{value:'000000004521'}})
  fireEvent.click(dialog.getByRole('button', {name:'保存收款资料'}))
  await waitFor(() => expect(api.put).toHaveBeenCalledExactlyOnceWith('/v1/payroll/bank-accounts/11', {
    holder:'合成户名', account:'000000004521', expected_version_id:3,
  }))
})
it('金额隐藏时即使响应仍带原值，也不显示金额、比例或发放方式，不能盲改', async () => {
  await ready(who(undefined, false)); expect(screen.queryByText('120000.00')).not.toBeInTheDocument()
  expect(screen.queryByText('0%')).not.toBeInTheDocument(); expect(screen.queryByText('年薪按比例月发，余额另行发放')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增薪资档案' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '复制为新档案' })).not.toBeInTheDocument()
})
it('复制前重读当前档案，保存零比例和空月薪，并带上本次读取的凭据', async () => {
  await ready(); fireEvent.click(screen.getByRole('button', { name: '复制为新档案' }))
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '另存新档案' })).toBeEnabled())
  expect(within(dialog).getByLabelText('年薪按比例月发的比例')).toHaveValue('0.00')
  expect(within(dialog).getByLabelText('月薪（元）')).toHaveValue('')
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新档案' }))
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/v1/hr/employees/11/salary-profile', expect.objectContaining({
    monthly_salary: null, annual_salary: '120000.00', monthly_payout_ratio: expect.stringMatching(/^0(\.0+)?$/), expected_configuration_token: token,
  })))
  expect(vi.mocked(api.get).mock.calls.filter(([p]) => p.includes('/salary-profiles?')).length).toBeGreaterThanOrEqual(2)
})
it('另一经办已保存时保留错误提示，旧表单不能反复提交，关闭重开后重新读取', async () => {
  vi.mocked(api.put).mockRejectedValue(new ApiError(409, { code: 'SALARY_CONFIGURATION_CHANGED', message: '薪资档案已变化，请重新打开核对后再保存' }))
  await ready(); fireEvent.click(screen.getByRole('button', { name: '复制为新档案' }))
  let dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '另存新档案' })).toBeEnabled())
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新档案' }))
  await screen.findByText('薪资档案已变化，请重新打开核对后再保存')
  expect(within(dialog).getByText('薪资档案尚未保存')).toBeInTheDocument()
  expect(within(dialog).queryByText('加载失败')).not.toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: '另存新档案' })).toBeDisabled()
  fireEvent.click(within(dialog).getByRole('button', { name: /取\s*消/ }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: '复制为新档案' })); dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '另存新档案' })).toBeEnabled())
  expect(api.put).toHaveBeenCalledTimes(1)
})
it('只收回金额许可会清空旧表单，迟到的完整金额响应不能恢复表单', async () => {
  const view = await ready()
  let finish!: (value: ReturnType<typeof history>) => void
  vi.mocked(api.get).mockImplementation(async path => path.includes('/salary-profiles?')
    ? await new Promise<ReturnType<typeof history>>(resolve => { finish = resolve }) as never
    : { total: 1, items: [{ id: 11, employee_no: 'S11', name: '合成员工' }] } as never)
  fireEvent.click(screen.getByRole('button', { name: '复制为新档案' })); await screen.findByText('正在重新读取原档案，请稍候…')
  view.rerender(page(who(undefined, false)))
  await act(async () => finish(history()))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(screen.queryByText('120000.00')).not.toBeInTheDocument()
  expect(api.put).not.toHaveBeenCalled()
})
it('人员后续页失败时不展示部分名单，不允许新增', async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.includes('page=1')) return { total: 2, items: [{ id: 11, employee_no: 'S11', name: '合成员工' }] } as never
    throw new Error('synthetic incomplete roster')
  })
  render(page()); await screen.findByText('人员名单未读完整，请重试。')
  expect(screen.queryByRole('combobox', { name: '选择员工' })).not.toBeInTheDocument(); expect(api.put).not.toHaveBeenCalled()
})
it('档案后续页变化时拒绝把两次读取合成一份设置', async () => {
  vi.mocked(api.get).mockImplementation(async path => ({ ...history(), total: 2,
    configuration_token: path.includes('page=1') ? token : 'b'.repeat(64), items: [{ ...row, id: path.includes('page=1') ? 21 : 22 }] }) as never)
  await expect(loadSalaryHistory(11)).rejects.toThrow('薪资档案有变化，请重新读取后核对。'); expect(api.put).not.toHaveBeenCalled()
})
it('集中发放档案可以另存，仍保留明确零比例并说明另配年度计划', async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/salary-profiles')) return { total: 1, items: [{ id: 11, employee_no: 'S11', name: '合成员工' }] } as never
    if (path.startsWith('/v1/hr/employees/11/salary-profiles?')) return { ...history(), items: [{ ...row, annual_payout_mode: 'quarterly' }] } as never
    throw new Error('Unexpected path ' + path)
  })
  await ready(); fireEvent.click(screen.getByRole('button', { name: '复制为新档案' }))
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '另存新档案' })).toBeEnabled())
  expect(within(dialog).getByText('年薪按自选月份集中发放')).toBeInTheDocument()
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新档案' }))
  await waitFor(() => expect(api.put).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ annual_payout_mode: 'quarterly', monthly_payout_ratio: expect.stringMatching(/^0(\.0+)?$/) })))
})
