import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi } from '../api/portal'
import { overtimeCompensationText } from '../utils/overtime-compensation'
import PortalPage from '../pages/PortalPage'

configure({asyncUtilTimeout:90000})
beforeEach(()=>{
  vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/attendance/summary') ? {summary:{},days:[]} as never :
    path.includes('/my/requests/page?') ? {total:0,items:[],page:1,page_size:50} as never : path.includes('/capabilities') ? {items:[]} as never : [] as never)
  vi.spyOn(portalApi,'createRequest').mockResolvedValue({instance_id:32,status:'pending',message:'已提交'})
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
const day='2027-05-08'
async function open(){
  render(<ConfigProvider locale={zhCN}><App><PortalPage user={{user_id:2,employee_id:9,username:'员工',roles:['staff'],permissions:['portal:access']}}/></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button',{name:/发起申请/}))
  const type=await screen.findByRole('combobox',{name:'类型'})
  fireEvent.mouseDown(type.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('调休（按请假审批）',{selector:'.ant-select-item-option-content'}))
  fill('标题','我的调休申请')
}
function fill(name:string,value:string){fireEvent.change(screen.getByLabelText(name),{target:{value}})}
it('员工按实际日期和时刻用唯一调休假别走请假审批，显示自己的余额和允许透支上限',async()=>{
  vi.spyOn(portalApi,'compLeaveTypes').mockImplementation(async date=>({on_date:date??'2026-12-01',items:[
    {id:7,key:'rest_earned',name:'加班调休',balance_unit:'hour',remaining_amount:'-1.00',balance_step:'0.5',allow_overdraft:true,overdraft_limit:'2.00'}]}))
  await open();expect(await screen.findByText('加班调休')).toBeInTheDocument()
  fill('开始日期',day); fill('结束日期',day)
  await screen.findByText(day+' 可用余额（含历年未到期部分）')
  expect(screen.getByText('-1.00 小时')).toBeInTheDocument();expect(screen.getByText('允许透支上限 2.00 小时')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}));await screen.findByText('请填写调休开始时间')
  expect(portalApi.createRequest).not.toHaveBeenCalled()
  fill('开始时间','13:00');fill('结束时间','13:30');fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
  await waitFor(()=>expect(portalApi.createRequest).toHaveBeenCalledWith({request_id:expect.any(String),title:'我的调休申请',request_type:'leave',
    detail:{leave_type:'rest_earned',start_date:day,end_date:day,start_time:'13:00',end_time:'13:30'}}))
})
it('当日调休假别无法确认时显示核对原因，不提交旧式调休单',async()=>{
  vi.spyOn(portalApi,'compLeaveTypes').mockResolvedValue({on_date:day,items:[]})
  await open();await screen.findByText('当前无法确认这一天适用的调休假别，请联系人事核对。')
  fill('开始日期',day);fill('结束日期',day);fill('开始时间','13:00');fill('结束时间','13:30')
  fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}));expect(portalApi.createRequest).not.toHaveBeenCalled()
})
it('只根据已核对的结果说明同一段加班如何补偿',()=>{
  expect(overtimeCompensationText({state:'verified',pay_mode:'ot_pay',effective_minutes:60,ratio:'2.5'},60)).toContain('2.5 倍计算加班费')
  expect(overtimeCompensationText({state:'verified',pay_mode:'compensatory',effective_minutes:60,compensatory_ratio:'1.5'},60)).toContain('1.5 小时调休')
  expect(overtimeCompensationText(undefined,60)).toBe('补偿方式待核对')
  expect(overtimeCompensationText({state:'review'},60)).toBe('补偿方式待核对')
  expect(overtimeCompensationText({state:'verified',pay_mode:'both'},60)).toBe('补偿方式待核对')
  expect(overtimeCompensationText(undefined,60,true)).toBe('考勤待重算')
})

it('从调休快捷入口发起需要证明的假别也须先上传原件', async () => {
  const file = new File(['12345'], '调休证明.png', {type:'image/png'})
  const id = 'aa771100-3300-4400-8800-000000000011'
  vi.spyOn(api,'upload').mockResolvedValue({id,filename:file.name,media_type:file.type,size_bytes:file.size})
  vi.spyOn(portalApi,'compLeaveTypes').mockImplementation(async date=>({on_date:date??'2026-12-01',
    items:[{id:8,key:'company_rest',name:'调休假',balance_unit:'hour',require_proof:true,
      remaining_amount:5,allow_overdraft:false,overdraft_limit:0,balance_step:.5}]}))
  await open();fill('开始日期',day);fill('结束日期',day);fill('开始时间','10:00');fill('结束时间','10:30')
  await screen.findByText(day+' 可用余额（含历年未到期部分）')
  fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
  await screen.findByText('请先上传这次请假的证明。')
  expect(portalApi.createRequest).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('选择请假证明'),{target:{files:[file]}})
  expect(api.upload).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button',{name:'确认上传〔'+file.name+'〕'}))
  await screen.findByText('已上传：调休证明.png');fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
  await waitFor(()=>expect(portalApi.createRequest).toHaveBeenCalledWith(expect.objectContaining({request_type:'leave',
    detail:{leave_type:'company_rest',start_date:day,end_date:day,start_time:'10:00',end_time:'10:30',proof_id:id}})))
})
