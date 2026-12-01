import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadBalance } from '../api/annual-balances'
import AnnualBalanceReview from '../components/AnnualBalanceReview'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['payroll:read', 'payroll:adjust'], visible = true): CurrentUser => ({ user_id: 2, username: '合成核定经办', employee_id: 11,
  roles: ['custom'], permissions, field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const result = () => ({ employee_id: 11, configuration_token: 'a'.repeat(64), amounts_hidden: false, can_review: true, original_period: '2026-11',
  state: { employee_id: 11, sources: [{ source_id: 'private-source', period: '2026-11', label: '公司垫付十一月个人社保' }],
    balances: [{ source_id: 'private-source', remaining: '500.00', recoverable: '0.00', waived: '0.00', received: '0.00', payroll_collected: '0.00' }] }, events: [] })
const page = (user = who()) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write"
  writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write', 'payroll:adjust'] }}>
  <AnnualBalanceReview employee={11} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => { vi.spyOn(api, 'get').mockResolvedValue(result() as never); vi.spyOn(api, 'post').mockResolvedValue({ id: 1 } as never) })
afterEach(() => { cleanup(); vi.restoreAllMocks() })

async function fillReview() {
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '确认保存核定' })).toBeEnabled())
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '核定原项目' }))
  fireEvent.click(await screen.findByText('2026-11 公司垫付十一月个人社保（剩余500.00元）', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '核定金额' }), { target: { value: '100' } })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '核定处理月份' }), { target: { value: '2026-12' } })
  fireEvent.keyDown(within(dialog).getByRole('textbox', { name: '核定处理月份' }), { key: 'Enter', code: 'Enter', keyCode: 13 })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '核定原因' }), { target: { value: '逐项核对后收回' } })
  return dialog
}

it('只读经办可以核对原来源和余额，无新增入口且不显示内部来源编号', async () => {
  render(page(who(['payroll:read']))); await screen.findByText('公司垫付十一月个人社保')
  expect(screen.getByText('500.00')).toBeInTheDocument(); expect(screen.queryByText('private-source')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增核定记录' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('金额隐藏时即使旧响应含金额和原因也不显示，不能新增核定', async () => {
  render(page(who(undefined, false))); await screen.findByText('当前角色的待扣金额和核定说明已隐藏。')
  await waitFor(() => expect(api.get).toHaveBeenCalled())
  expect(screen.queryByText('500.00')).not.toBeInTheDocument(); expect(screen.queryByText('公司垫付十一月个人社保')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增核定记录' })).not.toBeInTheDocument()
})
it('核定无需薪资档案写权限，保存前重读来源并提交选定项目和月份', async () => {
  render(page()); await screen.findByText('公司垫付十一月个人社保')
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' })); const dialog = await fillReview()
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-balances/11', expect.objectContaining({
    source_id: 'private-source', action: 'recover', amount: expect.stringMatching(/^100(\.0+)?$/), effective_period: '2026-12', reason: '逐项核对后收回', expected_configuration_token: 'a'.repeat(64),
  })))
  expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThanOrEqual(2)
})
it('收回金额许可后等待中的读取不能恢复旧核定弹窗', async () => {
  const view = render(page()); await screen.findByText('公司垫付十一月个人社保')
  let finish!: (value: ReturnType<typeof result>) => void
  vi.mocked(api.get).mockImplementationOnce(async () => await new Promise<ReturnType<typeof result>>(resolve => { finish = resolve }) as never)
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' })); await screen.findByText('正在重新核对原工资和待扣余额，请稍候…')
  view.rerender(page(who(undefined, false))); await act(async () => finish(result()))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(screen.queryByText('500.00')).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('资料不完整或重复来源时不把部分余额当作完整结果', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...result(), state: { ...result().state, balances: [] } } as never)
  await expect(loadBalance(11)).rejects.toThrow('待扣款来源或余额未读完整，请重新读取。')
})
it('缺少项目月份和金额时说明应补内容，不发送保存请求', async () => {
  // 与实际金额校验相同：未填必要内容时先在页面说明，不发请求。
  render(page()); await screen.findByText('公司垫付十一月个人社保'); fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  const dialog = await screen.findByRole('dialog'); await waitFor(() => expect(within(dialog).getByRole('button', { name: '确认保存核定' })).toBeEnabled())
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await screen.findByText('请选择原项目和处理月份，填写大于0的金额、原因；实际归还还须填写凭据。')
  expect(api.post).not.toHaveBeenCalled()
})

it('余额变化后拒绝旧表单再次提交，重开才重新读取', async () => {
  vi.mocked(api.post).mockRejectedValue(new ApiError(409, { code: 'ANNUAL_BALANCE_CHANGED', message: '待扣余额已经变化，请重新读取后核定。' }))
  render(page()); await screen.findByText('公司垫付十一月个人社保'); fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  const dialog = await fillReview(); fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await screen.findByText('待扣余额已经变化，请重新读取后核定。')
  expect(within(dialog).getByText('待扣款核定记录尚未保存')).toBeInTheDocument()
  expect(within(dialog).queryByText('加载失败')).not.toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: '确认保存核定' })).toBeDisabled(); expect(api.post).toHaveBeenCalledTimes(1)
  fireEvent.click(within(dialog).getByRole('button', { name: /取\s*消/ })); await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByRole('button', { name: '确认保存核定' })).toBeEnabled())
  expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThanOrEqual(3)
})

it('实际归还必须填收款凭据，核定收回不能冒作已经归还', async () => {
  render(page()); await screen.findByText('公司垫付十一月个人社保'); fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  const dialog = await fillReview()
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '核定处理方式' }))
  fireEvent.click(await screen.findByText('登记实际归还', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await screen.findByText('请选择原项目和处理月份，填写大于0的金额、原因；实际归还还须填写凭据。'); expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(within(dialog).getByRole('textbox', { name: '实际归还凭据' }), { target: { value: '已核对收款凭据001' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ action: 'receipt', reference: '已核对收款凭据001' })))
})
