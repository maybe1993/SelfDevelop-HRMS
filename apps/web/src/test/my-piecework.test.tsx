import { App } from 'antd'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import MyPieceworkPanel from '../components/MyPieceworkPanel'
import { PieceworkExplanationView } from '../components/PieceworkLines'
import PortalPage from '../pages/PortalPage'
import { payrollApi } from '../api/payroll'

configure({ asyncUtilTimeout: 90000 })
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it('本人明确零数量显示审核金额0，缺资料不能假称0',async()=>{
  vi.spyOn(api,'get').mockImplementation(async path=>({period:new URL('https://example.test'+path).searchParams.get('period'),item:null}) as never)
  render(<App><MyPieceworkPanel/></App>);await screen.findByText(/本月暂无计件明细/,{}, {timeout:90000})
  vi.mocked(api.get).mockImplementation(async path=>({period:new URL('https://example.test'+path).searchParams.get('period'),item:{status:'approved',amount:'0.00',review:{reason:'已审核零产量'},lines:[{project:'零产量项目',quantity:'0.0000',unit:'件',unit_price:'2.0000',source:'明确零产量',amount:'0.00'}]}}) as never)
  fireEvent.click(screen.getByRole('button',{name:'刷新本人计件明细'}));await screen.findByText('已通过审核，计件合计0.00元',{}, {timeout:90000})
  expect(screen.getByText('零产量项目')).toBeInTheDocument();expect(screen.queryByRole('button',{name:/保存|审核通过|录入/})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.every(([p])=>p.startsWith('/v1/payroll/piecework/my?'))).toBe(true)
})
it('失败和错误月份清掉原结果，不继续显示旧金额',async()=>{
  vi.spyOn(api,'get').mockImplementation(async path=>({period:new URL('https://example.test'+path).searchParams.get('period'),item:{status:'approved',amount:'586.69',review:{reason:'已核对'},lines:[]}}) as never)
  render(<App><MyPieceworkPanel/></App>);await screen.findByText('已通过审核，计件合计586.69元',{}, {timeout:90000})
  vi.mocked(api.get).mockResolvedValue({period:'1999-01',item:{status:'approved',amount:'999'}} as never)
  fireEvent.click(screen.getByRole('button',{name:'刷新本人计件明细'}))
  await waitFor(()=>expect(screen.queryByText(/计件合计586.69/)).not.toBeInTheDocument(),{timeout:90000})
  await screen.findByText(/本月计件资料无法核对/,{}, {timeout:90000});expect(screen.queryByText(/计件合计999/)).not.toBeInTheDocument()
})
it('本人可以按工作开始日核对同月份两段产量', async () => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    const period = new URL('https://example.test'+path).searchParams.get('period')!
    return { period, item: { status: 'approved', amount: '8.00', lines: [
      { project: '原任期项目', quantity: '4', unit: '件', unit_price: '2.0000', source: '原任期产量', amount: '8.00', work_term: `${period}-01` },
      { project: '返聘后项目', quantity: '0', unit: '件', unit_price: '2.0000', source: '返聘后产量', amount: '0.00', work_term: `${period}-21` },
    ] } } as never
  })
  render(<App><MyPieceworkPanel /></App>)
  expect(await screen.findByRole('columnheader', { name: '本段工作开始日' })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: /原任期项目.*-01.*8\.00/ })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: /返聘后项目.*-21.*0\.00/ })).toBeInTheDocument()
})
it('工资采用的计件明细单独展示，不重新按出勤比例折减',()=>{
  render(<PieceworkExplanationView value={{period:'2026-11',amount:'600.69',submitted_at:'2026-11-01',reviewed_at:'2026-11-02',message:'按已审核数量乘单价，未再次按出勤比例折减。',lines:[{project:'工资采用的原项目',quantity:'250.1250',unit:'件',unit_price:'2.3456',source:'审核来源',amount:'586.69'}]}}/>)
  expect(screen.getByText('已采用2026-11计件收入 600.69 元')).toBeInTheDocument();expect(screen.getByText('工资采用的原项目')).toBeInTheDocument()
})
it('200 条已采用的计件项目仅挂载可见行，仍可键盘滚到末行', async () => {
  const lines = Array.from({ length: 200 }, (_, index) => ({
    project: `计件项目 ${index + 1}`, quantity: '1', unit: '件', unit_price: '2', source: '合成审核', amount: '2.00',
  }))
  render(<PieceworkExplanationView value={{ period: '2026-11', amount: '400.00', submitted_at: '2026-11-01',
    reviewed_at: '2026-11-02', message: '已保存本次审核的明细。', lines }} />)
  const region = screen.getByRole('region', { name: '计件明细滚动区' })
  expect(within(region).getByText('计件项目 1')).toBeInTheDocument()
  expect(within(region).queryByText('计件项目 200')).not.toBeInTheDocument()
  const scroller = region.querySelector<HTMLElement>('.ant-table-tbody-virtual-holder')!
  Object.defineProperty(scroller, 'clientHeight', { value: 360 })
  region.focus()
  fireEvent.keyDown(region, { key: 'End' })
  await waitFor(() => expect(scroller.scrollTop).toBeGreaterThan(0))
  fireEvent.scroll(scroller)
  expect(await within(region).findByText('计件项目 200')).toBeInTheDocument()
  expect(within(region).queryByText('计件项目 1')).not.toBeInTheDocument()
}, 120000)
it('工资条查看明细与收件分别操作，实际确认后只读回收件状态',async()=>{
  const slip={payslip_id:1,detail_id:41,period:'2026-12',status:'locked',issued_at:null,acknowledged:false,
    gross_pay:'22350.69',si_employee:'0',hf_employee:'0',tax:'520.52',net_pay:'21830.17',final_net_pay:'21843.92'}
  vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/attendance/summary')
    ? {period:'2026-11',summary:{worked_days:0,absent_days:0,missing_punch_days:0,late_minutes:0,early_leave_minutes:0,ot_hours:0},days:[]} as never
    : path.includes('/capabilities') ? {items:[]} as never : [] as never)
  vi.spyOn(api,'post').mockResolvedValue({} as never)
  let received=false
  const acknowledge=vi.spyOn(payrollApi,'acknowledge').mockImplementation(async () => {
    received=true
    return {message:'已确认收到',acknowledged:true}
  })
  vi.spyOn(payrollApi,'myPayslips').mockImplementation(async () => [{...slip,acknowledged:received}])
  vi.spyOn(payrollApi,'myPayslipDetail').mockResolvedValue({...slip,attendance_period:{start_date:'2026-11-21',end_date:'2026-12-20'},salary_rate_explanation:{
    segments:[{start:'2026-12-01',end:'2026-12-15',monthly:'5100.00',workdays:10},{start:'2026-12-16',end:'2026-12-31',monthly:'5300.00',workdays:10}],
    workdays:20,weighted_monthly:'5200.00'},items:[{code:'PIECE',name:'已审核计件收入',amount:'600.69',item_type:'income',formula:'piecework_pay'}],adjustments:[{type:'supplement',amount:'15.00',reason:'补发三件产量'}, {type:'reversal',amount:'-1.25',reason:'更正上次差额'}]})
  render(<App><PortalPage user={{user_id:9,username:'合成员工',employee_id:3,roles:[],permissions:['portal:access']}}/></App>)
  fireEvent.click(await screen.findByRole('tab',{name:'工资条'}))
  const view=await screen.findByRole('button',{name:'查看明细'})
  const receipt=screen.getByRole('button',{name:'确认收到'})
  expect(screen.getByRole('columnheader',{name:'查看明细'})).toBeInTheDocument()
  expect(screen.getByRole('columnheader',{name:'收件状态'})).toBeInTheDocument()
  expect(view.closest('td')).not.toBe(receipt.closest('td'))
  fireEvent.click(view)
  expect(payrollApi.myPayslipDetail).toHaveBeenCalledWith(41)
  await screen.findByText('计件资料_已审核计件金额',{}, {timeout:90000})
  expect(screen.getByText('本次工资采用的考勤日期为 2026-11-21 至 2026-12-20。')).toBeInTheDocument()
  const adjustments = within(screen.getByRole('region', {name:'本期工资调整'}))
  expect(adjustments.getByText('调整前实发 21,830.17 元，调整后实发 21,843.92 元。')).toBeInTheDocument()
  expect(adjustments.getByText(/补发 15.00 元（补发三件产量）/)).toBeInTheDocument()
  expect(adjustments.getByText(/扣回 -1.25 元（更正上次差额）/)).toBeInTheDocument()
  expect(screen.getByText('本期月薪分段计算')).toBeInTheDocument()
  expect(screen.getByText(/折算月薪为 5200.00 元/)).toBeInTheDocument()
  expect(screen.queryByText(/缺勤按当天生效的工资标准折算/)).not.toBeInTheDocument()
  expect(screen.queryByText('piecework_pay')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  expect(acknowledge).not.toHaveBeenCalled()
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:/关\s*闭/}))
  fireEvent.click(receipt)
  const updatedRow=await screen.findByRole('row',{name:/2026-12.*已确认收到/})
  const payslipRow=within(updatedRow)
  expect(acknowledge.mock.calls).toEqual([[41]])
  expect(payslipRow.queryByRole('button',{name:'确认收到'})).not.toBeInTheDocument()
  expect(payslipRow.getByRole('button',{name:'查看明细'})).toBeInTheDocument()
})

it('续薪月无工作日期只展示计件金额和后台说明', () => {
  render(<PieceworkExplanationView value={{ period: '2026-11', amount: '0.00', lines: [],
    submitted_at: null, reviewed_at: null, message: '本工资期无实际工作日期。' }} />)
  expect(screen.getByText('计件收入 0.00 元')).toBeInTheDocument()
  expect(screen.getByText('本工资期无实际工作日期。')).toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})
