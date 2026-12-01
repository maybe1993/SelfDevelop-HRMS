import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi, type PersonalLeaveType } from '../api/portal'
import PortalPage from '../pages/PortalPage'

configure({asyncUtilTimeout:90000})
const kind:PersonalLeaveType={key:'study_leave',name:'学习假',special_kind:'normal',balance_unit:'hour',
 balance_step:'0.5',allow_overdraft:false,overdraft_limit:0,balance_state:'available',remaining_amount:12}
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/attendance/summary') ? {summary:{},days:[]} as never :
   path.includes('/my/requests/page?') ? {total:0,items:[],page:1,page_size:50} as never : path.includes('/capabilities') ? {items:[]} as never : [] as never)
 vi.spyOn(portalApi,'createRequest').mockResolvedValue({instance_id:32,status:'pending',message:'已提交'})
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
const fill=(name:string,value:string)=>fireEvent.change(screen.getByLabelText(name),{target:{value}})
async function choose(label:string,text:string){
 const el=await screen.findByRole('combobox',{name:label})
 fireEvent.mouseDown(el.closest('.ant-select')!.querySelector('.ant-select-selector')!)
 fireEvent.click(await screen.findByText(text,{selector:'.ant-select-item-option-content'}))
}
async function open(){
 render(<ConfigProvider locale={zhCN}><App><PortalPage user={{user_id:7,employee_id:9,username:'员工',roles:['staff'],permissions:['portal:access']}}/></App></ConfigProvider>)
 fireEvent.click(await screen.findByRole('button',{name:/发起申请/})); await choose('类型','请假');fill('标题','申请半天学习假')
}
it('普通员工可申请公司自定假别，并按选择的起始日期查看本人额度',async()=>{
 vi.spyOn(portalApi,'leaveTypes').mockImplementation(async date=>({on_date:date??'2026-12-01',items:[{...kind,remaining_amount:date?'8.00':'12.00'}],note:null}))
 await open();await choose('假别','学习假');await screen.findByText('2026 年度可用余额：12.00 小时')
 fill('开始日期','2027-01-08');fill('结束日期','2027-01-08')
 await screen.findByText('2027 年度可用余额：8.00 小时');fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
 await waitFor(()=>expect(portalApi.createRequest).toHaveBeenCalledWith(expect.objectContaining({request_type:'leave',detail:{
   leave_type:'study_leave',start_date:'2027-01-08',end_date:'2027-01-08'}})))
})
it('从普通请假选择调休也须填真实起止时刻，没有额度的假别给出原因',async()=>{
 vi.spyOn(portalApi,'leaveTypes').mockImplementation(async date=>({on_date:date??'2026-12-01',items:[
   {...kind,balance_state:'not_granted',remaining_amount:null},{...kind,key:'rest_earned',name:'调休假',special_kind:'compensatory'}],note:null}))
 await open();await choose('假别','学习假');await screen.findByText('该年度还没有可用额度，请联系人事核对。')
 await choose('假别','调休假');fill('开始日期','2027-01-08');fill('结束日期','2027-01-08')
 await screen.findByText('2027-01-08 可用调休余额（含历年未到期部分）：12 小时')
 fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}));await screen.findByText('请填写调休开始时间')
 expect(portalApi.createRequest).not.toHaveBeenCalled()
})

it('需要证明时先上传本人原件，调整请假日期后仍可随申请提交', async () => {
 const file = new File(['synthetic proof'], '合成凭据.pdf', {type:'application/pdf'})
 const id = 'aa771100-3300-4400-8800-000000000001'
 vi.spyOn(portalApi,'leaveTypes').mockImplementation(async date=>({on_date:date??'2026-12-01',items:[{...kind,require_proof:true}],note:null}))
 const uploaded = vi.spyOn(api,'upload').mockResolvedValue({id,filename:file.name,media_type:file.type,size_bytes:file.size})
 await open(); await choose('假别','学习假')
 fill('开始日期','2027-01-07');fill('结束日期','2027-01-07')
 await screen.findByText('2027 年度可用余额：12 小时')
 const picker=await screen.findByLabelText('选择请假证明')
 const wrong=new File(['sample'], '演练误选文件.pdf', {type:'application/pdf'})
 fireEvent.change(picker,{target:{files:[wrong]}})
 expect(await screen.findByText('待上传文件：'+wrong.name)).toBeInTheDocument()
 expect(uploaded).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole('button',{name:'取消选择'}))
 expect(screen.queryByRole('button',{name:/确认上传/})).not.toBeInTheDocument()
 expect(uploaded).not.toHaveBeenCalled()
 fireEvent.change(picker,{target:{files:[wrong]}})
 fireEvent.change(picker,{target:{files:[file]}})
 expect(screen.queryByText('待上传文件：'+wrong.name)).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
 await screen.findByText('请先上传这次请假的证明。')
 expect(uploaded).not.toHaveBeenCalled()
 expect(portalApi.createRequest).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole('button',{name:'确认上传〔'+file.name+'〕'}))
 await screen.findByText('已上传：合成凭据.pdf')
 fill('开始日期','2027-01-08');fill('结束日期','2027-01-08')
 await screen.findByText('2027 年度可用余额：12 小时')
 fireEvent.click(screen.getByRole('button',{name:/^提\s*交$/}))
 await waitFor(()=>expect(portalApi.createRequest).toHaveBeenCalledWith(expect.objectContaining({request_type:'leave',
   detail:{leave_type:kind.key,start_date:'2027-01-08',end_date:'2027-01-08',proof_id:id}})))
 expect(uploaded).toHaveBeenCalledTimes(1)
 const [path,body]=uploaded.mock.calls[0]
 expect(path).toBe('/v1/leave-proofs')
 expect((body.get('file') as File).name).toBe(file.name)
 expect(body.has('employee_id')).toBe(false)
})
