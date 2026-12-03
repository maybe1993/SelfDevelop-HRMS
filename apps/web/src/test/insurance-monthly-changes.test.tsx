import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { insuranceApi, supplementalCoverageApi, type InsuranceChanges } from '../api/insurance'
import InsurancePage from '../pages/InsurancePage'

configure({ asyncUtilTimeout: 90000 })
const token = 'd'.repeat(64)
const state: InsuranceChanges = { employee_id: 4, effective_month: '2024-04', configuration_token: token,
  coverage: {si:{status:'active',policy_name:'五险政策',declared_base:'6123.01'},hf:{status:'stopped'}},
  items:[{id:1,created_at:'2026-12-01',effective_month:'2024-03',reason:'内部合成原因',
    components:[{component:'hf',status:'stopped'}]}] }
beforeEach(() => {
  vi.spyOn(api,'get').mockResolvedValue({total:1,items:[{id:4,name:'所管员工',employee_no:'SYN4'}]} as never)
  vi.spyOn(insuranceApi,'listEnrollments').mockResolvedValue([])
  vi.spyOn(insuranceApi,'listPolicies').mockResolvedValue([{id:5,code:'SYN',name:'合成政策',effective_from:'2023-01-01',status:'active',rates:[]}])
  vi.spyOn(insuranceApi,'previewMonth').mockResolvedValue([])
  vi.spyOn(insuranceApi,'changes').mockResolvedValue(state)
  vi.spyOn(insuranceApi,'saveChanges').mockResolvedValue({id:2,idempotent:false,message:'已按指定月份保存'})
})
afterEach(() => {cleanup();vi.restoreAllMocks()})
async function choose(label: string, value: string) {
  const el = await screen.findByRole('combobox',{name:label})
  fireEvent.mouseDown(el.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  const menu = await waitFor(() => {
    const popup = document.getElementById(el.getAttribute('aria-controls') ?? '')?.closest<HTMLElement>('.ant-select-dropdown')
    expect(popup).toBeTruthy()
    return popup!
  })
  fireEvent.click(await within(menu).findByText(value,{selector:'.ant-select-item-option-content'}))
}
async function open(write = true, money = true) {
  const user: CurrentUser = {user_id:7,username:'人事',employee_id:3,roles:['configured'],permissions:write?['insurance:read','insurance:write']:['insurance:read'],
    field_visibility:money?{'insurance:view_base':{insurance:'visible'}}:{}}
  render(<ConfigProvider locale={zhCN}><App><InsurancePage user={user}/></App></ConfigProvider>)
  fireEvent.click(await screen.findByText('按月变更')); await choose('变更员工','所管员工（SYN4）')
  expect(screen.getByText('员工',{selector:'label'})).toBeVisible(); expect(screen.getByText('生效月份',{selector:'label'})).toBeVisible()
  expect(screen.getByLabelText('参保生效月份')).toHaveValue(''); expect(insuranceApi.changes).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('参保生效月份'),{target:{value:'2024-04'}})
  await waitFor(() => expect(insuranceApi.changes).toHaveBeenCalledWith(4,'2024-04')); await screen.findByText('2024-03')
}
it.each([false,true])('人事可以单独停五险或同时停两项，补办时保留选择的月份 %s',async both=>{
  await open();fireEvent.click(screen.getByRole('button',{name:'登记本月变更'}))
  fireEvent.click(screen.getByLabelText('五险'));await choose('五险办理方式','停缴')
  if (both){fireEvent.click(screen.getByLabelText('公积金'));await choose('公积金办理方式','停缴')}
  fireEvent.change(screen.getByLabelText('变更原因'),{target:{value:'按资料补办'}})
  fireEvent.click(screen.getByRole('button',{name:'保存变更'}))
  await screen.findByText('已按指定月份保存')
  expect(insuranceApi.saveChanges).toHaveBeenCalledWith({employee_id:4,effective_month:'2024-04',expected_configuration_token:token,
    request_id:expect.stringMatching(/^[0-9a-f-]{36}$/),reason:'按资料补办',components:both?[{component:'si',status:'stopped'},{component:'hf',status:'stopped'}]:[{component:'si',status:'stopped'}]})
})
it('单独变更公积金，明确填写适用政策及正数基数',async()=>{
  await open();fireEvent.click(screen.getByRole('button',{name:'登记本月变更'}))
  fireEvent.click(screen.getByLabelText('公积金'));await choose('公积金办理方式','参缴或变更基数')
  await choose('公积金政策','合成政策（2023-01-01 起）')
  fireEvent.change(screen.getByLabelText('公积金申报基数（元）'),{target:{value:'7680.00'}})
  fireEvent.change(screen.getByLabelText('变更原因'),{target:{value:'核定公积金'}})
  fireEvent.click(screen.getByRole('button',{name:'保存变更'}))
  await waitFor(()=>expect(insuranceApi.saveChanges).toHaveBeenCalledWith(expect.objectContaining({components:[{component:'hf',status:'active',policy_id:5,declared_base:'7680.00'}]})))
})
it.each([[false,true],[true,false]])('只读或隐藏基数的角色只查看变更 %s %s',async(write,money)=>{
  await open(write,money);expect(screen.queryByRole('button',{name:'登记本月变更'})).not.toBeInTheDocument()
  if(!money){expect(screen.queryByText(/6123.01/)).not.toBeInTheDocument();expect(screen.queryByText('内部合成原因')).not.toBeInTheDocument()}
})
it('人事补办旧月份时，能看到缺项提示，政策列表只含当月已生效的选择', async () => {
  vi.mocked(insuranceApi.changes).mockResolvedValue({ ...state, coverage: {
    si: { status: 'active', review_message: '五险的缴费比例没有填齐。' }, hf: { status: 'stopped' },
  } })
  vi.mocked(insuranceApi.listPolicies).mockResolvedValue([
    { id: 5, code: 'OLD', name: '当月生效政策', effective_from: '2024-04-30', status: 'active', rates: [] },
    { id: 6, code: 'FUTURE', name: '下月政策', effective_from: '2024-05-01', status: 'active', rates: [] },
  ])
  await open()
  expect(screen.getByText(/五险的缴费比例没有填齐/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '登记本月变更' }))
  fireEvent.click(screen.getByLabelText('公积金'))
  await choose('公积金办理方式', '参缴或变更基数')
  await choose('公积金政策', '当月生效政策（2024-04-30 起）')
  expect(screen.queryByText(/下月政策/)).not.toBeInTheDocument()
})


it.each([true, false])('商业保险使用当前员工范围，登记入口随角色设置变化（可登记 %s）', async write => {
  const first = { id: 2, employee_id: 4, kind: '团体意外险', insurer: '合成保险公司',
    start_date: '2027-02-01', end_date: '2028-01-31' }
  vi.spyOn(supplementalCoverageApi, 'list').mockResolvedValue({ items: [first], total: 1 })
  const save = vi.spyOn(supplementalCoverageApi, 'save').mockResolvedValue(first)
  const user: CurrentUser = { user_id: 7, username: '合成角色', employee_id: 3, roles: ['configured'],
    permissions: write ? ['insurance:read', 'insurance:write'] : ['insurance:read'] }
  render(<ConfigProvider locale={zhCN}><App><InsurancePage user={user}/></App></ConfigProvider>)
  fireEvent.click(await screen.findByText('商业保险'))
  await choose('选择保障员工', '所管员工（SYN4）')
  expect(await screen.findByText('团体意外险')).toBeVisible()
  if (!write) {
    expect(screen.queryByRole('button', { name: '登记保障' })).not.toBeInTheDocument()
    expect(save).not.toHaveBeenCalled()
    return
  }
  fireEvent.click(screen.getByRole('button', { name: '登记保障' }))
  fireEvent.change(screen.getByLabelText('险种'), { target: { value: '团体意外险' } })
  fireEvent.change(screen.getByLabelText('保险公司'), { target: { value: '合成保险公司' } })
  fireEvent.change(screen.getByLabelText('保障开始日期'), { target: { value: '2027-02-01' } })
  fireEvent.change(screen.getByLabelText('保障结束日期'), { target: { value: '2027-01-31' } })
  fireEvent.click(screen.getByRole('button', { name: '保存保障记录' }))
  expect(await screen.findByText('结束日期不能早于开始日期。')).toBeVisible()
  expect(save).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('保障结束日期'), { target: { value: '2028-01-31' } })
  fireEvent.click(screen.getByRole('button', { name: '保存保障记录' }))
  await waitFor(() => expect(save).toHaveBeenCalledWith({ employee_id: 4,
    kind: first.kind, insurer: first.insurer, start_date: first.start_date, end_date: first.end_date,
    request_id: expect.any(String) }))
  expect(await screen.findByText('保障已登记。')).toBeVisible()
})
