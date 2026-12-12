import { App } from 'antd'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SchedulePage from '../pages/SchedulePage'
import { scheduleApi, type LeaveItem } from '../api/schedule'
import type { CurrentUser } from '../api/client'
vi.mock('../components/SchedulePeriodWarnings',()=>({SchedulePeriodWarnings:()=>null}))
vi.mock('../components/ScheduleWeeklyWarnings',()=>({ScheduleWeeklyWarnings:()=>null}))
const row=(id:number,name:string,status:string,actions:LeaveItem['allowed_actions'],request=false):LeaveItem=>({id,employee_id:id,employee_name:name,leave_type:'personal',leave_type_label:'事假',start_date:'2026-11-02',end_date:'2026-11-02',leave_days:1,reason:null,status,allowed_actions:actions,requires_new_request:request})
const reader: CurrentUser = {
  user_id: 2, employee_id: 2, username: '请假查看角色', roles: [], permissions: ['leave:read'],
}
const writer: CurrentUser = { ...reader, permissions: ['leave:read', 'leave:write'] }
beforeEach(()=>{
 vi.spyOn(scheduleApi,'listSchedule').mockResolvedValue({items:[]})
 vi.spyOn(scheduleApi,'employees').mockResolvedValue({total:0,items:[]})
 vi.spyOn(scheduleApi,'shifts').mockResolvedValue([])
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
async function open(items:LeaveItem[], user = writer){
 vi.spyOn(scheduleApi,'leaves').mockResolvedValue({items,total:items.length})
 const view = render(<App><SchedulePage user={user}/></App>)
 await screen.findByRole('row',{name:new RegExp(items[0].employee_name!)})
 return view
}
it('审批撤销提示重新申请，手工恢复及待批、已批操作按明确能力显示',async()=>{
 await open([row(1,'审批撤销','cancelled',[],true),row(2,'手工撤销','cancelled',['approved']),row(3,'待批记录','pending',['approved','rejected']),row(4,'已批记录','approved',['cancelled'])])
 const managed=within(screen.getByRole('row',{name:/审批撤销/}));expect(managed.getByText('已撤销，请重新申请')).toBeInTheDocument();expect(managed.queryByRole('button')).not.toBeInTheDocument()
 expect(within(screen.getByRole('row',{name:/手工撤销/})).getByRole('button',{name:'批准'})).toBeEnabled()
 expect(within(screen.getByRole('row',{name:/待批记录/})).getAllByRole('button')).toHaveLength(2)
 expect(within(screen.getByRole('row',{name:/已批记录/})).getByRole('button',{name:'撤销'})).toBeEnabled()
})
it('有请假维护权时，空操作清单或旧接口没有操作清单仍不开放按钮',async()=>{
 await open([row(1,'空操作清单','cancelled',[]),row(2,'旧接口请假','approved',undefined)])
 expect(within(screen.getByRole('row',{name:/空操作清单/})).queryByRole('button')).not.toBeInTheDocument()
 expect(within(screen.getByRole('row',{name:/旧接口请假/})).queryByRole('button')).not.toBeInTheDocument()
})
it('只读人员即使收到允许操作的旧记录也只可查看', async () => {
  const update = vi.spyOn(scheduleApi, 'setLeaveStatus')
  await open([row(1, '待批请假', 'pending', ['approved', 'rejected']), row(2, '已批请假', 'approved', ['cancelled'])], reader)
  for (const name of ['批准', '驳回', '撤销']) {
    expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
  }
  expect(update).not.toHaveBeenCalled()
})
it.each([
  { label: '批准', status: 'pending', action: 'approved' },
  { label: '驳回', status: 'pending', action: 'rejected' },
  { label: '撤销', status: 'approved', action: 'cancelled' },
] as const)('只收回请假维护权后，原记录保留，旧$label按钮不能提交', async ({ label, status, action }) => {
  const update = vi.spyOn(scheduleApi, 'setLeaveStatus')
  const view = await open([row(1, '原请假记录', status, [action])])
  const staleButton = screen.getByRole('button', { name: label })
  view.rerender(<App><SchedulePage user={reader}/></App>)
  expect(await screen.findByRole('row', { name: /原请假记录/ })).toBeVisible()
  expect(screen.queryByRole('button', { name: label })).not.toBeInTheDocument()
  fireEvent.click(staleButton)
  expect(update).not.toHaveBeenCalled()
})
it('手工恢复失败保留原状态，重试成功后回读当前操作',async()=>{
 const act=vi.spyOn(scheduleApi,'setLeaveStatus').mockRejectedValueOnce(new Error('暂时无法保存')).mockResolvedValue({id:1,status:'approved',message:'已保存'})
 await open([row(1,'手工重试','cancelled',['approved'])]);fireEvent.click(screen.getByRole('button',{name:'批准'}));await screen.findByText('暂时无法保存');expect(act).toHaveBeenCalledTimes(1)
 vi.mocked(scheduleApi.leaves).mockResolvedValue({items:[row(1,'手工重试','approved',['cancelled'])],total:1})
 fireEvent.click(screen.getByRole('button',{name:'批准'}));await screen.findByRole('tab',{name:'请假记录',selected:true})
 expect(await screen.findByRole('button',{name:'撤销'})).toBeEnabled();expect(act.mock.calls).toEqual([[1,'approved'],[1,'approved']])
 expect(scheduleApi.listSchedule).not.toHaveBeenCalled()
})
