import { App, Modal } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { api, type CurrentUser } from '../api/client'
import type { TodoItem } from '../api/portal'
import DashboardPage from '../pages/DashboardPage'
import PortalPage from '../pages/PortalPage'
import { ApprovalContent } from '../components/ApprovalContent'

const actor=(visible=true,employeeId=11):CurrentUser=>({user_id:7,username:'合成审批账号',employee_id:employeeId,
  roles:['configured'],permissions:['portal:access'],field_visibility:visible?{'payroll:view_amount':{approval:'visible'}}:{}})
let readable:boolean
const item=():TodoItem=>({node_id:7,instance_id:9,business_type:'salary_adjust',node_name:'核对工资',applicant_id:3,
  can_act:readable,content_hidden:true,review_message:readable?null:'申请中需要核对的内容当前不能完整查看，请联系管理员调整角色设置后再处理。',
  form:{title:readable?'合成薪资申请':'***',applicant_name:'合成人员',new_salary:readable?'9600':'***',phone:'***',note:readable?'合成核对说明':'***'},submitted_at:null})
const view=(page:string,user=actor())=><MemoryRouter><App>{page==='dashboard'?<DashboardPage user={user}/>:<PortalPage user={user}/>}</App></MemoryRouter>
beforeEach(()=>{
  readable=true
  vi.spyOn(api,'get').mockImplementation(async path=>{
    if(path==='/v1/my/todo')return [item()] as never
    if(path.includes('/attendance/summary'))return {period:'2026-11',summary:{worked_days:0,absent_days:0,missing_punch_days:0,late_minutes:0,early_leave_minutes:0,ot_hours:0},days:[]} as never
    if(path.startsWith('/v1/my/requests/page?'))return {total:0,page:1,page_size:50,items:[]} as never
    if(path.includes('/capabilities'))return {items:[]} as never
    return [] as never
  })
  vi.spyOn(api,'post').mockResolvedValue({message:'合成审批已处理'} as never)
})
afterEach(async()=>{cleanup();Modal.destroyAll();await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000});vi.restoreAllMocks()})

it.each(['dashboard','portal'])('%s不能核对所需内容时只读展示，不显示通过或驳回',async page=>{
  readable=false;render(view(page,actor(false)))
  await screen.findByText('申请中需要核对的内容当前不能完整查看，请联系管理员调整角色设置后再处理。',{}, {timeout:90000})
  expect(screen.getByText('调整后工资（元）')).toBeInTheDocument()
  expect(screen.queryByText('9600')).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:/通\s*过/})).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:/驳\s*回/})).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it.each(['dashboard','portal'])('%s显示可核对的工资明细，再按正常确认提交',async page=>{
  render(view(page));await screen.findByText('9600',{}, {timeout:90000})
  if(page==='dashboard')expect(screen.getByText('调薪')).toBeInTheDocument()
  expect(screen.getByText('调整后工资（元）')).toBeInTheDocument()
  expect(screen.getByText('手机号')).toBeInTheDocument()
  expect(screen.queryByText('13812348000')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:/通\s*过/}))
  await screen.findByRole('dialog',{name:'通过该申请？'},{timeout:90000})
  const buttons=screen.getAllByRole('button',{name:/通\s*过/});fireEvent.click(buttons[buttons.length-1]!)
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/my/todo/7/act',{action:'approve',comment:undefined}),{timeout:90000})
})

it.each(['dashboard','portal'])('%s只收回内容显示许可也销毁旧审批确认，恢复不重开',async page=>{
  const result=render(view(page));fireEvent.click(await screen.findByRole('button',{name:/通\s*过/},{timeout:90000}))
  await screen.findByRole('dialog',{name:'通过该申请？'},{timeout:90000})
  readable=false;result.rerender(view(page,actor(false)))
  await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000})
  expect(api.post).not.toHaveBeenCalled()
  readable=true;result.rerender(view(page))
  await screen.findByText('9600',{}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})

it.each(['dashboard','portal'])('%s同账号更换员工关联时清旧确认',async page=>{
  const result=render(view(page));fireEvent.click(await screen.findByRole('button',{name:/通\s*过/},{timeout:90000}))
  await screen.findByRole('dialog',{name:'通过该申请？'},{timeout:90000})
  result.rerender(view(page,actor(true,12)))
  await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000})
  expect(api.post).not.toHaveBeenCalled()
})

it.each(['dashboard','portal'])('%s旧审批结果迟到时不显示旧提示，也不再刷新旧账号',async page=>{
  let finish!:(value:unknown)=>void
  vi.mocked(api.post).mockImplementationOnce(async()=>await new Promise<unknown>(resolve=>{finish=resolve}) as never)
  const result=render(view(page));fireEvent.click(await screen.findByRole('button',{name:/通\s*过/},{timeout:90000}))
  await screen.findByRole('dialog',{name:'通过该申请？'},{timeout:90000})
  const buttons=screen.getAllByRole('button',{name:/通\s*过/});fireEvent.click(buttons[buttons.length-1]!)
  await waitFor(()=>expect(finish).toBeTypeOf('function'),{timeout:90000})
  readable=false;result.rerender(view(page,actor(false)))
  await screen.findByText('申请中需要核对的内容当前不能完整查看，请联系管理员调整角色设置后再处理。',{}, {timeout:90000})
  const reads=vi.mocked(api.get).mock.calls.filter(([path])=>path==='/v1/my/todo').length
  await act(async()=>{finish({message:'旧账号的审批结果不得显示'})})
  expect(screen.queryByText('旧账号的审批结果不得显示')).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.filter(([path])=>path==='/v1/my/todo')).toHaveLength(reads)
})

it('旧字段名称碰到对象自带属性时仍显示可读内容，不执行或渲染内部名称',()=>{
  render(<App><ApprovalContent item={{...item(),form:{constructor:'原单内容',toString:'原单补充说明'}}}/></App>)
  expect(screen.getByText('原单内容')).toBeInTheDocument()
  expect(screen.getByText('原单补充说明')).toBeInTheDocument()
  expect(screen.queryByText('constructor')).not.toBeInTheDocument();expect(screen.queryByText('toString')).not.toBeInTheDocument()
})

it.each([['personal', '事假'], ['unknown_type', '假别待核对'], ['***', '***']])('审批旧单假别 %s 的显示', (key, expected) => {
  render(<App><ApprovalContent item={{...item(), business_type:'leave', form:{leave_type:key}}}/></App>)
  expect(screen.getByText(expected)).toBeVisible()
  expect(screen.queryByText(/personal|unknown_type/)).not.toBeInTheDocument()
})

it('只展示当前审批步骤可见的自定义假别名', () => {
  const request = {...item(), business_type:'leave', leave_type_label:'家庭照护假'}
  const view = render(<App><ApprovalContent item={{...request, form:{leave_type:'care'}}}/></App>)
  expect(screen.getByText('家庭照护假')).toBeVisible()
  expect(screen.queryByText('care')).not.toBeInTheDocument()
  view.rerender(<App><ApprovalContent item={{...request, form:{}}}/></App>)
  expect(screen.queryByText('家庭照护假')).not.toBeInTheDocument()
})
