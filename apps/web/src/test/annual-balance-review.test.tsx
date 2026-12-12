import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadBalance, type BalanceEvent } from '../api/annual-balances'
import AnnualBalanceReview from '../components/AnnualBalanceReview'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['payroll:read', 'payroll:adjust'], visible = true): CurrentUser => ({ user_id: 2, username: '合成薪资专员', employee_id: 11,
  roles: ['custom'], permissions, field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const currentPath = '/v1/payroll/annual-balances/11'
const priorPeriod = '2026-09'
const priorPath = `${currentPath}?prior_period=${priorPeriod}`
const priorOption = `原任期（最后一笔工资 ${priorPeriod}）`
const result = (employee = 11) => ({ employee_id: employee, configuration_token: 'a'.repeat(64), amounts_hidden: false, can_review: true, original_period: '2026-11',
  prior_period: null as string | null, prior_periods: [] as string[],
  state: { employee_id: employee, sources: [{ source_id: 'private-source', period: '2026-11', label: '公司垫付十一月个人社保' }],
    balances: [{ source_id: 'private-source', remaining: '500.00', recoverable: '0.00', waived: '0.00', received: '0.00', payroll_collected: '0.00' }] }, events: [] as BalanceEvent[] })
const currentResult = () => ({ ...result(), prior_periods: [priorPeriod] })
const priorResult = () => ({ ...currentResult(), original_period: priorPeriod, prior_period: priorPeriod, configuration_token: 'b'.repeat(64),
  state: { employee_id: 11, sources: [{ source_id: 'prior-source', period: priorPeriod, label: '原任期垫付款' }],
    balances: [{ ...result().state.balances[0], source_id: 'prior-source', remaining: '230.00', received: '50.00' }] },
  events: [{ event_id: 1, effective_period: '2026-10', action: 'receipt', amount: '50.00', reason: '原任期已收到部分归还', reference: '原任期旧凭据' }] })
const page = (user = who(), employee = 11) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write"
  writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write', 'payroll:adjust'] }}>
  <AnnualBalanceReview employee={employee} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => { vi.spyOn(api, 'get').mockResolvedValue(result() as never); vi.spyOn(api, 'post').mockResolvedValue({ id: 1 } as never) })
afterEach(() => { cleanup(); vi.restoreAllMocks() })

async function fillReview(option = '2026-11 公司垫付十一月个人社保（剩余500.00元）') {
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '确认保存核定' })).toBeEnabled())
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '核定原项目' }))
  fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('spinbutton', { name: '核定金额' }), { target: { value: '100' } })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '核定处理月份' }), { target: { value: '2026-12' } })
  fireEvent.keyDown(within(dialog).getByRole('textbox', { name: '核定处理月份' }), { key: 'Enter', code: 'Enter', keyCode: 13 })
  fireEvent.change(within(dialog).getByRole('textbox', { name: '核定原因' }), { target: { value: '逐项核对后收回' } })
  return dialog
}

async function chooseTerm(label: string) {
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '待扣款任期' }))
  fireEvent.click(await screen.findByText(label, { selector: '.ant-select-item-option-content' }))
}

it('只读人员可以核对原来源和余额，无新增入口且不显示内部来源编号', async () => {
  render(page(who(['payroll:read']))); await screen.findByText('公司垫付十一月个人社保')
  expect(screen.getByText('500.00')).toBeInTheDocument(); expect(screen.queryByText('private-source')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增核定记录' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
it('金额隐藏时即使旧响应含金额和原因也不显示，不能新增核定', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...currentResult(), events: priorResult().events } as never)
  render(page(who(undefined, false))); await screen.findByText('当前角色的待扣金额和核定说明已隐藏。')
  await waitFor(() => expect(api.get).toHaveBeenCalled())
  expect(screen.queryByText('500.00')).not.toBeInTheDocument(); expect(screen.queryByText('公司垫付十一月个人社保')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增核定记录' })).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: '待扣款任期' })).not.toBeInTheDocument()
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
})
it('核定无需薪资档案写权限，保存前重读来源并提交选定项目和月份', async () => {
  render(page()); await screen.findByText('公司垫付十一月个人社保')
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' })); const dialog = await fillReview()
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/annual-balances/11', expect.objectContaining({
    source_id: 'private-source', action: 'recover', amount: expect.stringMatching(/^100(\.0+)?$/), effective_period: '2026-12', reason: '逐项核对后收回', expected_configuration_token: 'a'.repeat(64),
  })))
  expect(vi.mocked(api.post).mock.calls[0]?.[1]).not.toHaveProperty('prior_period')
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

it('原任期查询、刷新、保存及保存后重读均采用所选任期，实际归还单独登记', async () => {
  vi.mocked(api.get).mockImplementation(async path => (path === priorPath ? priorResult() : currentResult()) as never)
  render(page()); await screen.findByText('公司垫付十一月个人社保')
  await chooseTerm(priorOption)
  await screen.findByText('原任期旧凭据')
  expect(screen.queryByText('公司垫付十一月个人社保')).not.toBeInTheDocument()
  expect(screen.getByText('返聘后的年度工资从零开始计算。原任期的待收款、减免和实际归还由薪资专员单独核对和登记。')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: '重新读取待扣款' }))
  await screen.findByText('原任期垫付款')
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  const dialog = await fillReview('2026-09 原任期垫付款（剩余230.00元）')
  expect(within(dialog).getByPlaceholderText('选择实际处理月份')).toBeInTheDocument()
  expect(within(dialog).getByText('本次处理只计入原任期的手工核对记录。', { exact: false })).toBeInTheDocument()
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: '核定处理方式' }))
  fireEvent.click(await screen.findByText('登记实际归还', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(within(dialog).getByRole('textbox', { name: '实际归还凭据' }), { target: { value: '原任期新收款凭据' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '确认保存核定' }))

  await waitFor(() => expect(api.post).toHaveBeenCalledWith(currentPath, expect.objectContaining({ prior_period: priorPeriod,
    expected_configuration_token: 'b'.repeat(64), source_id: 'prior-source', action: 'receipt', effective_period: '2026-12', reference: '原任期新收款凭据',
  })))
  await screen.findByText('原任期核定已保存，请单独核对这段任期的待收款和实际归还。')
  await waitFor(() => expect(vi.mocked(api.get).mock.calls).toEqual([[currentPath], [priorPath], [priorPath], [priorPath], [priorPath]]))
  await chooseTerm('本次任职')
  await screen.findByText('公司垫付十一月个人社保')
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
})

it('切回本次任职后忽略迟到的原任期余额和凭据', async () => {
  let finish!: (value: ReturnType<typeof priorResult>) => void
  vi.mocked(api.get).mockImplementation(async path => path === priorPath
    ? await new Promise<ReturnType<typeof priorResult>>(resolve => { finish = resolve }) as never : currentResult() as never)
  render(page()); await screen.findByText('公司垫付十一月个人社保')
  await chooseTerm(priorOption)
  await waitFor(() => expect(api.get).toHaveBeenLastCalledWith(priorPath))
  expect(screen.queryByText('公司垫付十一月个人社保')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '新增核定记录' })).toBeDisabled()
  await chooseTerm('本次任职')
  await screen.findByText('公司垫付十一月个人社保')
  await act(async () => finish(priorResult()))
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
  expect(screen.queryByText('原任期垫付款')).not.toBeInTheDocument()
})

it('更换员工会关闭原任期表单，并从新员工的本次任职重新读取', async () => {
  const next = result(12)
  next.state.sources[0].label = '另一位员工的当前余额'
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === priorPath) return priorResult() as never
    return (path === currentPath ? currentResult() : next) as never
  })
  const view = render(page()); await screen.findByText('公司垫付十一月个人社保')
  await chooseTerm(priorOption); await screen.findByText('原任期垫付款')
  fireEvent.click(screen.getByRole('button', { name: '新增核定记录' }))
  await fillReview('2026-09 原任期垫付款（剩余230.00元）')
  view.rerender(page(who(), 12)); await screen.findByText('另一位员工的当前余额')
  expect(api.get).toHaveBeenLastCalledWith('/v1/payroll/annual-balances/12')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: '待扣款任期' })).not.toBeInTheDocument()
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('原任期读取拒绝其他员工、其他任期和错误的最后工资月份', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ ...priorResult(), employee_id: 12 } as never)
    .mockResolvedValueOnce(currentResult() as never)
    .mockResolvedValueOnce({ ...priorResult(), original_period: '2026-08' } as never)
  await expect(loadBalance(11, priorPeriod)).rejects.toThrow('待扣款资料未读完整，请重新读取。')
  await expect(loadBalance(11, priorPeriod)).rejects.toThrow('返回的待扣款任期与选择不一致，请重新读取。')
  await expect(loadBalance(11, priorPeriod)).rejects.toThrow('返回的待扣款任期与选择不一致，请重新读取。')
})

it('服务端隐藏金额时不提供原任期选项、原金额和核定凭据', async () => {
  vi.mocked(api.get).mockResolvedValue({ ...currentResult(), amounts_hidden: true, events: priorResult().events } as never)
  render(page()); await screen.findByText('当前角色的待扣金额和核定说明已隐藏。')
  expect(screen.queryByRole('combobox', { name: '待扣款任期' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新增核定记录' })).not.toBeInTheDocument()
  expect(screen.queryByText('500.00')).not.toBeInTheDocument()
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
})

it('服务器拒绝读取员工后清除已显示的原任期月份、金额和凭据', async () => {
  vi.mocked(api.get).mockImplementation(async path => (path === priorPath ? priorResult() : currentResult()) as never)
  render(page()); await screen.findByText('公司垫付十一月个人社保')
  await chooseTerm(priorOption); await screen.findByText('原任期旧凭据')
  vi.mocked(api.get).mockRejectedValueOnce(new ApiError(404, { code: 'NOT_FOUND', message: '员工不存在或无权访问' }))
  fireEvent.click(screen.getByRole('button', { name: '重新读取待扣款' }))
  await screen.findByText('员工不存在或无权访问')
  expect(screen.queryByText(priorOption)).not.toBeInTheDocument()
  expect(screen.queryByText('230.00')).not.toBeInTheDocument()
  expect(screen.queryByText('原任期旧凭据')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '新增核定记录' })).toBeDisabled()
})
