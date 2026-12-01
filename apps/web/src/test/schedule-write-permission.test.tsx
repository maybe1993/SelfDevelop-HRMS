import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SchedulePage from '../pages/SchedulePage'
import { scheduleApi } from '../api/schedule'
import { schedulingApi, type LeaveTypeConfig } from '../api/scheduling'
import type { CurrentUser } from '../api/client'
vi.mock('../components/SchedulePeriodWarnings',()=>({SchedulePeriodWarnings:()=>null}))
vi.mock('../components/ScheduleWeeklyWarnings',()=>({ScheduleWeeklyWarnings:()=>null}))
const user=(permissions:string[],roles:string[]=[]):CurrentUser=>({is_super: roles.length > 0, user_id:1,username:'test',employee_id:3,roles,permissions})
const type={id:1,key:'personal',name:'事假',paid:false,unit:'day',annual_quota:null,quota_mode:'none',allow_half_day:true,status:'active'} as LeaveTypeConfig
beforeEach(()=>{
 vi.spyOn(scheduleApi,'listSchedule').mockResolvedValue({items:[]});vi.spyOn(scheduleApi,'employees').mockResolvedValue({total:0,items:[]});vi.spyOn(scheduleApi,'shifts').mockResolvedValue([])
 vi.spyOn(scheduleApi,'holidays').mockResolvedValue([]);vi.spyOn(scheduleApi,'leaves').mockResolvedValue({total:0,items:[]});vi.spyOn(schedulingApi,'listLeaveTypes').mockResolvedValue([type])
 vi.spyOn(scheduleApi,'assign');vi.spyOn(scheduleApi,'cycle');vi.spyOn(scheduleApi,'clear');vi.spyOn(scheduleApi,'upsertHolidays');vi.spyOn(schedulingApi,'deleteLeaveType')
})
afterEach(()=>{Modal.destroyAll();cleanup();vi.restoreAllMocks()})
async function open(current:CurrentUser|undefined,tab='排班计划'){
 const view=render(<App><SchedulePage user={current}/></App>)
 if(tab!=='排班计划')fireEvent.click(await screen.findByRole('tab',{name:tab}))
 await waitFor(()=>expect(scheduleApi.listSchedule).toHaveBeenCalled())
 if(tab==='假期类型')await screen.findByText('事假')
 else await screen.findByRole('button',{name:/刷新/})
 return view
}
const entry=['批量排班','倒班循环排班','清空本月','录入节假日/调休','新增假期类型','编辑','删除']
for(const [label,current] of [['只读',user(['attendance:read'])],['仅请假写入',user(['leave:write'])],['无账号',undefined]] as const){
 it.each(['排班计划','节假日调休','假期类型'])(`${label}账号在%s不显示写入口，仍能读取`,async tab=>{
  await open(current,tab)
  for(const text of entry)expect(screen.queryByRole('button',{name:new RegExp(text)})).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  if(tab==='假期类型')expect(screen.getByText('事假')).toBeInTheDocument()
 })
}
it.each([['考勤写入',user(['attendance:write'])],['超级管理员',user([],['super_admin'])],['系统管理员',user([],['system_admin'])]] as const)('%s保留三类入口及编辑、删除确认',async(_,current)=>{
 await open(current);fireEvent.click(screen.getByRole('button',{name:/批量排班/}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('tab',{name:'节假日调休'}));fireEvent.click(await screen.findByRole('button',{name:/录入节假日/}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('tab',{name:'假期类型'}));await screen.findByText('事假');fireEvent.click(await screen.findByRole('button',{name:'编辑'}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('button',{name:'删除'}));const confirm=await screen.findByRole('dialog');fireEvent.click(within(confirm).getByRole('button',{name:/取\s*消/}));expect(schedulingApi.deleteLeaveType).not.toHaveBeenCalled()
})
it.each([
 ['批量排班','排班计划','批量排班'],['循环排班','排班计划','倒班循环排班'],['清空确认','排班计划','清空本月'],
 ['节假日表单','节假日调休','录入节假日/调休'],['假别表单','假期类型','编辑'],['假别删除确认','假期类型','删除'],
])('%s在撤去权限时关闭，恢复权限不自动重开',async(_,tab,button)=>{
 const view=await open(user(['attendance:write']),tab);fireEvent.click(await screen.findByRole('button',{name:new RegExp(button)}));await screen.findByRole('dialog')
 view.rerender(<App><SchedulePage user={user(['attendance:read'])}/></App>);await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 for(const text of entry)expect(screen.queryByRole('button',{name:new RegExp(text)})).not.toBeInTheDocument()
 view.rerender(<App><SchedulePage user={user(['attendance:write'])}/></App>);expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
 expect(scheduleApi.assign).not.toHaveBeenCalled();expect(scheduleApi.cycle).not.toHaveBeenCalled();expect(scheduleApi.clear).not.toHaveBeenCalled();expect(scheduleApi.upsertHolidays).not.toHaveBeenCalled();expect(schedulingApi.deleteLeaveType).not.toHaveBeenCalled()
})
it('假别读取失败时不提供写入口，重试成功后恢复',async()=>{
 vi.mocked(schedulingApi.listLeaveTypes).mockRejectedValueOnce(new Error('暂时无法读取'))
 render(<App><SchedulePage user={user(['attendance:write'])}/></App>);fireEvent.click(await screen.findByRole('tab',{name:'假期类型'}));await screen.findByText('加载失败');expect(screen.queryByRole('button',{name:/新增假期类型/})).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));expect(await screen.findByRole('button',{name:/新增假期类型/})).toBeEnabled()
})

it('人事可编辑各假别的余额单位、步长及透支规则，关闭透支保存为零',async()=>{
 const save=vi.spyOn(schedulingApi,'updateLeaveType').mockResolvedValue({id:1,message:'设置已保存'})
 vi.mocked(schedulingApi.listLeaveTypes).mockResolvedValue([{...type,balance_unit:'hour',balance_step:'0.5',allow_overdraft:true,overdraft_limit:'3'}])
 await open(user(['attendance:write']),'假期类型');fireEvent.click(screen.getByRole('button',{name:/编辑/}))
 const dialog=await screen.findByRole('dialog')
 expect(within(dialog).getByLabelText('最小计算步长')).toHaveValue('0.5')
 const input=within(dialog).getByLabelText('余额不足时')
 fireEvent.mouseDown(input.closest('.ant-select')!.querySelector('.ant-select-selector')!)
 fireEvent.click(await screen.findByText('不允许透支',{selector:'.ant-select-item-option-content'}))
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(save).toHaveBeenCalledWith(1,expect.objectContaining({balance_unit:'hour',balance_step:0.5,allow_overdraft:false,overdraft_limit:0})),{timeout:90000})
},120000)
