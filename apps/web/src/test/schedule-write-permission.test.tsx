import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import SchedulePage from '../pages/SchedulePage'
import { AppShell } from '../components/AppShell'
import { scheduleApi } from '../api/schedule'
import { schedulingApi, type LeaveTypeConfig } from '../api/scheduling'
import type { CurrentUser } from '../api/client'
vi.mock('../components/SchedulePeriodWarnings',()=>({SchedulePeriodWarnings:()=>null}))
vi.mock('../components/ScheduleWeeklyWarnings',()=>({ScheduleWeeklyWarnings:()=>null}))
const user=(permissions:string[],roles:string[]=[]):CurrentUser=>({is_super: roles.length > 0, user_id:1,username:'test',employee_id:3,roles,permissions})
const attendanceWriter = user(['attendance:read', 'attendance:write'])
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
const entry=['批量排班','按分组补排','倒班循环排班','清空本月','录入节假日/调休','新增假期类型','编辑','删除']
for(const [label,current] of [['考勤只读',user(['attendance:read'])],['考勤只读并有请假写入',user(['attendance:read', 'leave:write'])]] as const){
 it.each(['排班计划','节假日调休','假期类型'])(`${label}账号在%s不显示写入口，仍能读取`,async tab=>{
  await open(current,tab)
  for(const text of entry)expect(screen.queryByRole('button',{name:new RegExp(text)})).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('tab', {name: '请假记录'})).not.toBeInTheDocument()
  expect(scheduleApi.leaves).not.toHaveBeenCalled()
  if(tab==='假期类型')expect(screen.getByText('事假')).toBeInTheDocument()
 })
}
it.each([
  { permissions: ['attendance:read'], visible: true },
  { permissions: ['leave:read'], visible: true },
  { permissions: ['attendance:write'], visible: false },
  { permissions: ['leave:write'], visible: false },
])('菜单只按考勤或请假查看权限显示排班与请假 $permissions', async ({ permissions, visible }) => {
  render(<MemoryRouter initialEntries={['/attendance/schedule']}><AppShell user={user(permissions)} onLogout={() => {}}><span>页面内容</span></AppShell></MemoryRouter>)
  if (visible) {
    expect(await screen.findByRole('link', { name: '排班与请假' })).toHaveAttribute('href', '/attendance/schedule')
  } else {
    expect(screen.queryByRole('link', { name: '排班与请假' })).not.toBeInTheDocument()
    expect(screen.queryByText('考勤管理')).not.toBeInTheDocument()
  }
})
it.each([['考勤查看和写入',attendanceWriter],['超级管理员',user([],['super_admin'])],['系统管理员',user([],['system_admin'])]] as const)('%s保留三类入口及编辑、删除确认',async(_,current)=>{
 await open(current);fireEvent.click(screen.getByRole('button',{name:/批量排班/}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('tab',{name:'节假日调休'}));fireEvent.click(await screen.findByRole('button',{name:/录入节假日/}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('tab',{name:'假期类型'}));await screen.findByText('事假');fireEvent.click(await screen.findByRole('button',{name:'编辑'}));expect(await screen.findByRole('dialog')).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:5000})
 fireEvent.click(screen.getByRole('button',{name:'删除'}));const confirm=await screen.findByRole('dialog');fireEvent.click(within(confirm).getByRole('button',{name:/取\s*消/}));expect(schedulingApi.deleteLeaveType).not.toHaveBeenCalled()
})
it.each([
 ['批量排班','排班计划','批量排班'],['按分组补排','排班计划','按分组补排'],['循环排班','排班计划','倒班循环排班'],['清空确认','排班计划','清空本月'],
 ['节假日表单','节假日调休','录入节假日/调休'],['假别表单','假期类型','编辑'],['假别删除确认','假期类型','删除'],
])('%s在撤去权限时关闭，恢复权限不自动重开',async(_,tab,button)=>{
 const view=await open(attendanceWriter,tab);fireEvent.click(await screen.findByRole('button',{name:new RegExp(button)}));await screen.findByRole('dialog')
 view.rerender(<App><SchedulePage user={user(['attendance:read'])}/></App>);await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 fireEvent.click(await screen.findByRole('tab', { name: tab }))
 if (tab === '假期类型') await screen.findByText('事假')
 else await screen.findByRole('button', { name: /刷新/ })
 for(const text of entry)expect(screen.queryByRole('button',{name:new RegExp(text)})).not.toBeInTheDocument()
 view.rerender(<App><SchedulePage user={attendanceWriter}/></App>)
 fireEvent.click(await screen.findByRole('tab', { name: tab }))
 expect(await screen.findByRole('button', { name: new RegExp(button) })).toBeEnabled()
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
 expect(scheduleApi.assign).not.toHaveBeenCalled();expect(scheduleApi.cycle).not.toHaveBeenCalled();expect(scheduleApi.clear).not.toHaveBeenCalled();expect(scheduleApi.upsertHolidays).not.toHaveBeenCalled();expect(schedulingApi.deleteLeaveType).not.toHaveBeenCalled()
})
it('假别读取失败时不提供写入口，重试成功后恢复',async()=>{
 vi.mocked(schedulingApi.listLeaveTypes).mockRejectedValueOnce(new Error('暂时无法读取'))
 render(<App><SchedulePage user={attendanceWriter}/></App>);fireEvent.click(await screen.findByRole('tab',{name:'假期类型'}));await screen.findByText('加载失败');expect(screen.queryByRole('button',{name:/新增假期类型/})).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));expect(await screen.findByRole('button',{name:/新增假期类型/})).toBeEnabled()
})

it('人事可编辑各假别的余额单位、步长及透支规则，关闭透支保存为零',async()=>{
 const save=vi.spyOn(schedulingApi,'updateLeaveType').mockResolvedValue({id:1,message:'设置已保存'})
 vi.mocked(schedulingApi.listLeaveTypes).mockResolvedValue([{...type,balance_unit:'hour',balance_step:'0.5',allow_overdraft:true,overdraft_limit:'3'}])
 await open(attendanceWriter,'假期类型');fireEvent.click(screen.getByRole('button',{name:/编辑/}))
 const dialog=await screen.findByRole('dialog')
 expect(within(dialog).getByLabelText('最小计算步长')).toHaveValue('0.5')
 const input=within(dialog).getByLabelText('余额不足时')
 fireEvent.mouseDown(input.closest('.ant-select')!.querySelector('.ant-select-selector')!)
 fireEvent.click(await screen.findByText('不允许透支',{selector:'.ant-select-item-option-content'}))
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(save).toHaveBeenCalledWith(1,expect.objectContaining({balance_unit:'hour',balance_step:0.5,allow_overdraft:false,overdraft_limit:0})),{timeout:90000})
},120000)

const dayShift = { id: 11, name: '白班', code: 'DAY', standard_minutes: 480, crosses_midnight: false }
const nightShift = { ...dayShift, id: 12, name: '夜班', code: 'NIGHT', crosses_midnight: true }
function loadScheduleChange(required: boolean) {
  vi.mocked(scheduleApi.listSchedule).mockResolvedValue({ items: [{
    employee_id: 3, work_date: '2026-12-07', shift_id: dayShift.id, shift_name: dayShift.name,
    shift_code: dayShift.code, source: 'manual', schedule_change_approval_required: required,
  }] })
  vi.mocked(scheduleApi.employees).mockResolvedValue({ total: 1, items: [{ id: 3, employee_no: 'T003', name: '调班演示员工' }] })
  vi.mocked(scheduleApi.shifts).mockResolvedValue([dayShift, nightShift])
}

it.each([
  { required: true, permissions: ['attendance:read'] },
  { required: false, permissions: ['attendance:read', 'attendance:write'] },
])('只读或未启用审批时仍能看原班，没有调班申请入口 $permissions $required', async ({ required, permissions }) => {
  loadScheduleChange(required)
  await open(user(permissions))
  expect(await screen.findByText('白班')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '申请调班' })).not.toBeInTheDocument()
})

it('申请调班失败可重试，送审显示工时提醒并保留原班', async () => {
  loadScheduleChange(true)
  const notice = '调班申请已提交。工时提醒：本周已排 13.00 小时，超过 12.00 小时的上限。'
  const send = vi.spyOn(scheduleApi, 'requestChange')
    .mockRejectedValueOnce(new Error('暂时未收到申请结果，请重试'))
    .mockResolvedValueOnce({ instance_id: 23, status: 'pending', message: notice })
  await open(user(['attendance:read', 'attendance:write']))
  fireEvent.click(await screen.findByRole('button', { name: '申请调班' }))
  const dialog = await screen.findByRole('dialog')
  await selectChoice(dialog, '申请班次', '夜班（NIGHT）')
  fireEvent.change(within(dialog).getByLabelText('调班原因'), { target: { value: '支援夜班' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '提交审批' }))
  await within(dialog).findByText('暂时未收到申请结果，请重试')
  fireEvent.click(within(dialog).getByRole('button', { name: '提交审批' }))
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2))
  expect(send.mock.calls[0][0]).toEqual({
    employee_id: 3, work_date: '2026-12-07', expected_shift_id: 11, new_shift_id: 12,
    reason: '支援夜班', request_id: expect.any(String),
  })
  expect(send.mock.calls[1][0]).toEqual(send.mock.calls[0][0])
  expect(scheduleApi.assign).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(await screen.findByText('白班')).toBeInTheDocument()
  expect(await screen.findByText(notice)).toBeVisible()
})

async function selectChoice(dialog: HTMLElement, label:string, value:string) {
 const el=within(dialog).getByLabelText(label)
 fireEvent.mouseDown(el.closest('.ant-select')!.querySelector('.ant-select-selector')!)
 const list=await waitFor(()=>{
   const dropdown=document.getElementById(el.getAttribute('aria-controls') ?? '')?.closest<HTMLElement>('.ant-select-dropdown')
   expect(dropdown).toBeTruthy();return dropdown!
 })
 fireEvent.click(await within(list).findByText(value,{selector:'.ant-select-item-option-content'}))
}
it.each([
 {mode:'none',label:'不清零（长期有效）',value:'rolling_months',months:0},
 {mode:'year_end',label:'每年年底清零',value:'year_end',months:12},
 {mode:'period_end',label:'每隔指定月数，在月底清零',value:'period_end',months:6},
 {mode:'designated_month',label:'每年或每两年在指定月月底清零',value:'designated_month',months:24},
])('人事按指定日期设置调休清零 $mode',async config=>{
 const save=vi.spyOn(schedulingApi,'updateLeaveType').mockResolvedValue({id:8,message:'已保存'})
 vi.mocked(schedulingApi.listLeaveTypes).mockResolvedValue([type,{...type,id:8,key:'rest_earned',name:'合成调休',special_kind:'compensatory',
   balance_unit:'hour',balance_step:0.5,allow_overdraft:false,expiry_months:36,comp_expiry_mode:'rolling_months'}])
 await open(attendanceWriter,'假期类型')
 const row=(await screen.findByText('合成调休')).closest('tr')!
 fireEvent.click(within(row).getByRole('button',{name:/编辑/}))
 const dialog=await screen.findByRole('dialog')
 expect(await within(dialog).findByText(/原调休有效期为 36 个月/)).toBeInTheDocument()
 await selectChoice(dialog,'未用调休何时清零',config.label)
 if(config.mode==='period_end') fireEvent.change(within(dialog).getByLabelText('每隔几个月清零'),{target:{value:'6'}})
 if(config.mode==='designated_month') await selectChoice(dialog,'清零频率','每两年')
 if(['period_end','designated_month'].includes(config.mode)){
   fireEvent.change(within(dialog).getByLabelText('一次清零的年份'),{target:{value:'2027'}})
   await selectChoice(dialog,'一次清零的月份','6月')
 }
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(save).toHaveBeenCalledWith(8,expect.objectContaining({
   comp_expiry_mode:config.value,expiry_months:config.months,comp_expiry_month:['period_end','designated_month'].includes(config.mode)?6:null,
   comp_expiry_anchor_year:['period_end','designated_month'].includes(config.mode)?2027:null,
 })),{timeout:90000})
},120000)

it.each([
  { codes: ['attendance:read'], visible: false },
  { codes: ['attendance:read', 'attendance:schedule_export'], visible: true },
])('排班导出按单独权限显示 $visible', async ({codes, visible}) => {
  await open(user(codes), '排班计划')
  await screen.findByRole('button', { name: /刷新/ })
  expect(!!screen.queryByRole('button', { name: '导出本月排班' })).toBe(visible)
})

it('仅在有重算权限时可重算选中员工的当天考勤', async () => {
  loadScheduleChange(false)
  const recalculate = vi.spyOn(schedulingApi, 'recalculate').mockResolvedValue({
    computed_days: 1, start_date: '2026-12-07', end_date: '2026-12-07', message: '当天考勤已重算',
  })
  const view = await open(user(['attendance:read', 'attendance:calculate']))
  fireEvent.click(await screen.findByRole('button', { name: '重算当天' }))
  const confirm = await screen.findByRole('dialog')
  expect(within(confirm).getByText('调班演示员工 · 2026-12-07')).toBeInTheDocument()
  fireEvent.click(within(confirm).getByRole('button', { name: '开始重算' }))
  await waitFor(() => expect(recalculate).toHaveBeenCalledExactlyOnceWith({
    employee_ids: [3], start_date: '2026-12-07', end_date: '2026-12-07',
  }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

  fireEvent.click(await screen.findByRole('button', { name: '重算当天' }))
  await screen.findByRole('dialog')
  view.rerender(<App><SchedulePage user={attendanceWriter}/></App>)
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(await screen.findByText('白班')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '重算当天' })).not.toBeInTheDocument()
  expect(recalculate).toHaveBeenCalledTimes(1)
})

it('节假日说明按适用的加班规则，调休补班日仍作工作日', async () => {
  await open(attendanceWriter, '节假日调休')
  expect(screen.getByText(/节假日出勤按当天适用的加班规则计时和补偿/)).toBeVisible()
  expect(screen.getByText(/调休补班日按工作日处理/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /录入节假日/ }))
  const dialog = await screen.findByRole('dialog')
  await selectChoice(dialog, '性质', '法定节假日')
  expect(within(dialog).queryByText(/3\s*倍/)).not.toBeInTheDocument()
})
