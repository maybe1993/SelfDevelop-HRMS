import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import PortalPage from '../pages/PortalPage'
import { api, ApiError, type CurrentUser } from '../api/client'
import { portalApi, type MyRequest } from '../api/portal'

const user=(id=3):CurrentUser=>({user_id:id,username:'合成员工',employee_id:id,roles:['custom-role'],permissions:['portal:access']})
const page=(number:number,total=123,prefix='合成申请')=>({total,page:number,page_size:50,
 items:Array.from({length:Math.max(0,Math.min(50,total-(number-1)*50))},(_,i)=>{
  const id=total-(number-1)*50-i
  return {instance_id:id,business_type:'leave',title:prefix+id,status:'withdrawn',submitted_at:null} as MyRequest
 })})
type Page=ReturnType<typeof page>
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/attendance/summary')
  ? {period:'2026-11',summary:{worked_days:0,absent_days:0,missing_punch_days:0,late_minutes:0,early_leave_minutes:0,ot_hours:0},days:[]} as never
  : path.includes('/capabilities')?{items:[]} as never:[] as never)
 vi.spyOn(api,'post').mockResolvedValue({} as never)
 vi.spyOn(portalApi,'myRequestsPage').mockImplementation(async n=>page(n))
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
async function open(){const result=render(<App><PortalPage user={user()}/></App>);fireEvent.click(await screen.findByRole('tab',{name:'我的申请'}));return result}
it('123条申请可翻到第3页和最后一条，不把前50条当作全部',async()=>{
 await open();await screen.findByText('合成申请123');expect(screen.getByText('共 123 条申请')).toBeInTheDocument()
 fireEvent.click(screen.getByTitle('2'));await screen.findByText('合成申请73');expect(screen.queryByText('合成申请123')).not.toBeInTheDocument()
 fireEvent.click(screen.getByTitle('3'));await screen.findByText('合成申请1');expect(screen.queryByText('合成申请73')).not.toBeInTheDocument()
 expect(portalApi.myRequestsPage).toHaveBeenCalledWith(3);expect(api.post).not.toHaveBeenCalled()
})
it('第2页失败清除旧申请，重试仍读取第2页',async()=>{
 await open();await screen.findByText('合成申请123');vi.mocked(portalApi.myRequestsPage).mockRejectedValueOnce(new Error('503'))
 fireEvent.click(screen.getByTitle('2'));await screen.findByText('申请记录暂时无法读取，原记录没有改变。')
 expect(screen.queryByText('合成申请123')).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByText('合成申请73')
 expect(vi.mocked(portalApi.myRequestsPage).mock.calls.at(-1)).toEqual([2])
})
it.each(['success','failure'])('刷新后旧分页请求%s不能覆盖新的申请',async kind=>{
 await open();await screen.findByText('合成申请123')
 let resolve!:(v:Page)=>void;let reject!:(e:Error)=>void
 vi.mocked(portalApi.myRequestsPage).mockImplementationOnce(()=>new Promise((a,b)=>{resolve=a;reject=b}))
 fireEvent.click(screen.getByTitle('2'));await waitFor(()=>expect(portalApi.myRequestsPage).toHaveBeenCalledWith(2))
 vi.mocked(portalApi.myRequestsPage).mockImplementation(async n=>page(n,123,'新申请'))
 fireEvent.click(screen.getByRole('button',{name:/刷新/}));await screen.findByText('新申请73')
 await act(async()=>{if(kind==='success')resolve(page(2));else reject(new Error('old failed'))})
 expect(screen.getByText('新申请73')).toBeInTheDocument();expect(screen.queryByText('合成申请73')).not.toBeInTheDocument()
 expect(screen.queryByText('申请记录暂时无法读取，原记录没有改变。')).not.toBeInTheDocument()
})
it('分页内容重复时暂停展示并允许重试，不显示可操作旧行',async()=>{
 const bad=page(1);bad.items[1]=bad.items[0]
 vi.mocked(portalApi.myRequestsPage).mockResolvedValueOnce(bad)
 await open();await screen.findByText('申请记录暂时无法读取，原记录没有改变。');expect(screen.queryByText('合成申请123')).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByText('合成申请123')
})
it('切换账号后旧申请响应不能恢复到新账号',async()=>{
 let resolve!:(v:Page)=>void
 vi.mocked(portalApi.myRequestsPage).mockImplementationOnce(()=>new Promise(a=>{resolve=a}))
 const v=await open();vi.mocked(portalApi.myRequestsPage).mockImplementation(async n=>page(n,123,'新账号申请'))
 v.rerender(<App><PortalPage user={user(4)}/></App>);fireEvent.click(await screen.findByRole('tab',{name:'我的申请'}));await screen.findByText('新账号申请123')
 await act(async()=>resolve(page(1)));expect(screen.queryByText('合成申请123')).not.toBeInTheDocument();expect(screen.getByText('新账号申请123')).toBeInTheDocument()
})
it('旧申请空标题及未知状态采用通俗说明，保留原编号供操作',async()=>{
 vi.mocked(portalApi.myRequestsPage).mockResolvedValueOnce({total:1,page:1,page_size:50,items:[{instance_id:7,business_type:'leave',title:'  ',status:'old_internal_state',submitted_at:null}]})
 await open();await screen.findByText('请假申请');expect(screen.getByText('状态待核对')).toBeInTheDocument();expect(screen.queryByText('old_internal_state')).not.toBeInTheDocument()
})
it('当前页超出最新总数时重新读取实际末页，不误报没有申请',async()=>{
 await open();await screen.findByText('合成申请123');fireEvent.click(screen.getByTitle('3'));await screen.findByText('合成申请1')
 vi.mocked(portalApi.myRequestsPage).mockImplementation(async n=>page(n,1,'剩余申请'))
 fireEvent.click(screen.getByRole('button',{name:/刷新/}));await screen.findByText('剩余申请1');expect(vi.mocked(portalApi.myRequestsPage).mock.calls.at(-1)).toEqual([1])
})

it('人事和薪资类申请显示具体中文类型，空标题也能分辨申请用途',async()=>{
 const kinds=['regular','transfer','resign','contract','salary_adjust','si_change','training']
 vi.mocked(portalApi.myRequestsPage).mockResolvedValueOnce({total:kinds.length,page:1,page_size:50,
  items:kinds.map((business_type,i)=>({instance_id:507-i,business_type,title:'',status:'withdrawn',submitted_at:null}))})
 await open();await screen.findByText('调薪申请')
 for(const label of ['转正','调动','离职','合同','调薪','参保变更','培训']){
  expect(screen.getByText(label,{selector:'.ant-table-cell'})).toBeInTheDocument()
  expect(screen.getByText(`${label}申请`)).toBeInTheDocument()
 }
 expect(screen.queryByText('其他申请')).not.toBeInTheDocument()
 expect(screen.queryByText('salary_adjust')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})

it('旧申请类型碰到对象自带属性时仍显示可读说明，不渲染函数或内部名称',async()=>{
 vi.mocked(portalApi.myRequestsPage).mockResolvedValueOnce({total:1,page:1,page_size:50,items:[{instance_id:701,business_type:'constructor',title:'',status:'withdrawn',submitted_at:null}]})
 await open();await screen.findByText('待核对的申请')
 expect(screen.getByText('其他申请',{selector:'.ant-table-cell'})).toBeInTheDocument()
 expect(screen.queryByText('constructor')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})

it.each(['contract', 'salary_adjust'])('旧%s只保留详情和办理记录，现行申请可重提', async business_type => {
 const message='原申请缺少可核对的资料，请另发新申请。'
 const base={business_type,status:'rejected',submitted_at:null}
 vi.mocked(portalApi.myRequestsPage).mockResolvedValueOnce({total:2,page:1,page_size:50,items:[
  {...base,instance_id:72,title:'旧申请',can_resubmit:false,resubmit_message:message},
  {...base,instance_id:71,title:'现行申请',can_resubmit:true}]})
 await open()
 const old=within((await screen.findByText('旧申请')).closest('tr')!)
 await waitFor(() => expect(old.getByText(message)).toBeVisible())
 expect(old.getByRole('button',{name:'办理记录'})).toBeVisible()
 expect(old.queryByRole('button',{name:'重新提交'})).not.toBeInTheDocument()
 const current=within(screen.getByText('现行申请').closest('tr')!)
 expect(current.getByRole('button',{name:'重新提交'})).toBeVisible()
})

it.each([
  new ApiError(0, { code: 'NETWORK_UNAVAILABLE', message: '暂时无法确认操作结果。' }),
  new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '没有收到完整内容。' }),
  new ApiError(503, { code: 'SERVICE_UNAVAILABLE', message: '服务暂不可用。' }),
  undefined,
])('申请结果未确认时先提示核对原记录，重试仍沿用原请求编号（%#）', async error => {
  vi.spyOn(portalApi, 'trainingCatalog').mockResolvedValue([{
    plan_id: 18, title: '合成审批培训', course_name: '合成课程', description: null, training_date: '2026-12-20',
    location: '合成教室', duration_hours: '2.00', capacity: 10, enrolled: 2, seats_left: 5, enrolled_by_me: false,
    approval_required: true, reservation_status: null,
  }])
  const submit = vi.spyOn(portalApi, 'createRequest').mockRejectedValueOnce(error)
    .mockResolvedValueOnce({ instance_id: 124, status: 'pending', message: '已提交' })
  await open()
  fireEvent.click(screen.getByRole('tab', { name: '培训工作台' }))
  fireEvent.click(await screen.findByRole('button', { name: '申请参加' }))
  const dialog = within(await screen.findByRole('dialog', { name: '发起申请' }))
  fireEvent.change(dialog.getByLabelText('说明（可选）'), { target: { value: '合成培训说明' } })
  fireEvent.click(dialog.getByRole('button', { name: /^提\s*交$/ }))

  expect(await screen.findByText(/到“我的申请”核对。找不到这次申请，再回到当前表单重试/)).toBeVisible()
  expect(dialog.getByLabelText('说明（可选）')).toHaveValue('合成培训说明')
  expect(submit).toHaveBeenCalledTimes(1)

  fireEvent.click(dialog.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(2))
  expect(submit.mock.calls[0][0].request_id).toBeTruthy()
  expect(submit.mock.calls[1][0]).toEqual(submit.mock.calls[0][0])
})
