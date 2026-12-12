import { App, Modal } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AttendanceWorkbenchPage from '../pages/AttendanceWorkbenchPage'
import AttendanceReportPage from '../pages/AttendanceReportPage'
import { schedulingApi, type MonthlyReportRow, type LeaveQuotaRow } from '../api/scheduling'
import type { CurrentUser } from '../api/client'
const user=(permissions:string[],roles:string[]=[]):CurrentUser=>({is_super: roles.length > 0, user_id:1,username:'合成账号',employee_id:null,permissions,roles})
const reader=user(['attendance:read','leave:read'])
const calculator=user(['attendance:read','attendance:calculate'])
const quotaWriter=user(['leave:read','leave:write'])
const all=user(['attendance:read','attendance:calculate','leave:read','leave:write'])
const monthRow={employee_id:1,employee_name:'合成月报',employee_no:'A001',period:'2026-11',should_come_days:1,actual_days:1,workday_ot_minutes:0,restday_ot_minutes:0,holiday_ot_minutes:0,late_minutes:0,early_leave_minutes:0,absent_days:0,missing_punch_days:0,leave_days_by_type:{}} as MonthlyReportRow
const quotaRow={id:1,employee_id:1,employee_name:'合成额度',leave_type:'annual',leave_type_label:'年假',year:2026,granted_days:'5',used_days:'0',reserved_days:'0',remaining_days:5,source:'tenure',remark:null} as unknown as LeaveQuotaRow
const preview={quota_id:1,year:2026,granted_days:'5',used_days:'0',reserved_days:'0',managed_used_days:'0',managed_reserved_days:'0',preview_token:'a'.repeat(64),needs_review:true,last_confirmed_days:null,records:[],reviews:[]}
const view=(kind:'workbench'|'report',who?:CurrentUser)=> <App>{kind==='workbench'?<AttendanceWorkbenchPage user={who}/>:<AttendanceReportPage user={who}/>}</App>
beforeEach(()=>{
 vi.spyOn(schedulingApi,'listShifts').mockResolvedValue([])
 vi.spyOn(schedulingApi,'listDaily').mockResolvedValue({total:0,items:[]})
 vi.spyOn(schedulingApi,'recalculationStatus').mockResolvedValue({pending_count:0} as never)
 vi.spyOn(schedulingApi,'recalculate').mockResolvedValue({message:'合成重算已完成'} as never)
 vi.spyOn(schedulingApi,'monthlyReport').mockResolvedValue({period:'2026-11',items:[monthRow]})
 vi.spyOn(schedulingApi,'leaveQuotas').mockResolvedValue({items:[quotaRow]})
 vi.spyOn(schedulingApi,'generateMonthlyReport').mockResolvedValue({count:1,period:'2026-11',message:'合成月报已刷新'})
 vi.spyOn(schedulingApi,'calcAnnualQuota').mockResolvedValue({count:1,message:'合成年假已计算'})
 vi.spyOn(schedulingApi,'previewQuotaReview').mockResolvedValue(preview)
 vi.spyOn(schedulingApi,'confirmQuotaReview')
})
afterEach(()=>{cleanup();Modal.destroyAll();vi.restoreAllMocks()})
const recalcButton=()=>screen.queryByRole('button',{name:/重新计算/})
it.each([
 ['只读',reader,false],['无账号',undefined,false],['仅维护',user(['attendance:write']),false],['仅重算',calculator,true],['维护和重算',user(['attendance:write','attendance:calculate']),true],['管理员',user([],['super_admin']),true],
] as const)('工作台重算权限：%s',async(_,who,allowed)=>{
 render(view('workbench',who));await waitFor(()=>expect(schedulingApi.recalculationStatus).toHaveBeenCalled());await screen.findByRole('button',{name:/刷新/})
 expect(!!recalcButton()).toBe(allowed)
 if(allowed)await waitFor(()=>expect(recalcButton()).toBeEnabled())
 expect(schedulingApi.recalculate).not.toHaveBeenCalled()
})
it.each([
 ['只读',reader,false,false,false],['无账号',undefined,false,false,false],['仅维护',user(['attendance:write']),false,false,false],['仅重算',calculator,true,false,false],['仅假期写',user(['leave:write']),false,true,false],['假期读写',quotaWriter,false,true,true],['管理员',user([],['system_admin']),true,true,true],
] as const)('报表按各自权限开放：%s',async(_,who,monthly,annual,review)=>{
 render(view('report',who))
 if(who?.is_super||who?.permissions.includes('attendance:read')) await screen.findByText('合成月报')
 else {await screen.findByText('当前账号无权查看考勤月报。');expect(schedulingApi.monthlyReport).not.toHaveBeenCalled()}
 expect(!!screen.queryByRole('button',{name:/生成\/刷新月报/})).toBe(monthly)
 fireEvent.click(screen.getByText('假期额度'))
 if(who?.is_super||who?.permissions.includes('leave:read')) await screen.findByText('合成额度')
 else {await screen.findByText('当前账号无权查看假期额度。');expect(schedulingApi.leaveQuotas).not.toHaveBeenCalled()}
 expect(!!screen.queryByRole('button',{name:/按司龄计算年假额度/})).toBe(annual);expect(!!screen.queryByRole('button',{name:'核对旧账'})).toBe(review)
 expect(schedulingApi.generateMonthlyReport).not.toHaveBeenCalled();expect(schedulingApi.calcAnnualQuota).not.toHaveBeenCalled()
})
it.each(['撤去权限','切换账号'] as const)('工作台%s关闭旧重算确认',async kind=>{
 const r=render(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());fireEvent.click(recalcButton()!);await screen.findByRole('dialog')
 r.rerender(view('workbench',kind==='撤去权限'?reader:{...calculator,user_id:2}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());expect(schedulingApi.recalculate).not.toHaveBeenCalled()
 r.rerender(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
it.each(['撤去权限','切换账号'] as const)('报表%s关闭历史额度表单与二次确认',async kind=>{
 const r=render(view('report',quotaWriter));await screen.findByText('当前账号无权查看考勤月报。');fireEvent.click(screen.getByText('假期额度'));fireEvent.click(await screen.findByRole('button',{name:'核对旧账'}))
 fireEvent.change(await screen.findByLabelText('核对后的历史已用天数'),{target:{value:'0'}});fireEvent.change(screen.getByLabelText('核对依据'),{target:{value:'合成核对'}});fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'查看确认内容'}));await screen.findByRole('button',{name:'确认保存'})
 r.rerender(view('report',kind==='撤去权限'?reader:{...quotaWriter,user_id:2}));await waitFor(()=>expect(screen.queryAllByRole('dialog')).toHaveLength(0));expect(schedulingApi.confirmQuotaReview).not.toHaveBeenCalled()
})
it('重算权限独立于维护权限，明确确认后只提交一次',async()=>{
 render(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());fireEvent.click(recalcButton()!);expect(schedulingApi.recalculate).not.toHaveBeenCalled();fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'开始重算'}));await waitFor(()=>expect(schedulingApi.recalculate).toHaveBeenCalledTimes(1))
})
it('有各自权限时月报和年假分别正常提交',async()=>{
 render(view('report',all));await screen.findByText('合成月报');fireEvent.click(screen.getByRole('button',{name:/生成\/刷新月报/}));await waitFor(()=>expect(schedulingApi.generateMonthlyReport).toHaveBeenCalledTimes(1));fireEvent.click(screen.getByText('假期额度'));await screen.findByText('合成额度');fireEvent.click(screen.getByRole('button',{name:/按司龄计算年假额度/}));await waitFor(()=>expect(schedulingApi.calcAnnualQuota).toHaveBeenCalledTimes(1))
})
it('月报区分有实际记录的时长和旧统计', async () => {
 vi.mocked(schedulingApi.monthlyReport).mockResolvedValue({
  period: '2026-11', items: [{...monthRow, late_minutes: 7, early_leave_minutes: 2, actual_late_minutes: 0}],
 })
 render(view('report', reader))
 await screen.findByText('合成月报')
 expect(screen.getByRole('columnheader', {name: '已记录的实际迟到'})).toBeInTheDocument()
 expect(screen.getByTitle('原统计 7 分钟')).toHaveTextContent('0 分钟')
 expect(screen.getByText('2 分钟（原统计）')).toBeInTheDocument()
})
it('工作台资料读取失败时重算仍禁用',async()=>{
 vi.mocked(schedulingApi.listDaily).mockRejectedValue(new Error('合成断网'));render(view('workbench',calculator));await screen.findByText('本月考勤资料未完整读取');expect(recalcButton()).toBeDisabled()
})
it.each(['成功','失败'] as const)('旧账号重算%s不向新账号显示结果',async kind=>{
 let resolve!:(v:never)=>void;let reject!:(e:Error)=>void;vi.mocked(schedulingApi.recalculate).mockImplementation(()=>new Promise((a,b)=>{resolve=a;reject=b}))
 const r=render(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());fireEvent.click(recalcButton()!);fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'开始重算'}));await waitFor(()=>expect(schedulingApi.recalculate).toHaveBeenCalledTimes(1))
 r.rerender(view('workbench',reader));await act(async()=>{if(kind==='成功')resolve({message:'旧账号重算结果'} as never);else reject(new Error('旧账号重算结果'))});expect(screen.queryByText('旧账号重算结果')).not.toBeInTheDocument();expect(recalcButton()).not.toBeInTheDocument()
})
it.each(['成功','失败'] as const)('旧账号月报读取%s不覆盖新账号',async kind=>{
 let resolve!:(v:{period:string;items:MonthlyReportRow[]})=>void;let reject!:(e:Error)=>void
 vi.mocked(schedulingApi.monthlyReport).mockImplementationOnce(()=>new Promise((a,b)=>{resolve=a;reject=b})).mockResolvedValue({period:'2026-11',items:[{...monthRow,employee_name:'新账号月报'}]})
 const r=render(view('report',reader));await waitFor(()=>expect(schedulingApi.monthlyReport).toHaveBeenCalledTimes(1));r.rerender(view('report',{...reader,user_id:2}));await screen.findByText('新账号月报')
 await act(async()=>{if(kind==='成功')resolve({period:'2026-11',items:[{...monthRow,employee_name:'旧账号月报'}]});else reject(new Error('旧账号读取失败'))});expect(screen.getByText('新账号月报')).toBeInTheDocument();expect(screen.queryByText('旧账号月报')).not.toBeInTheDocument();expect(screen.queryByText('旧账号读取失败')).not.toBeInTheDocument()
})
it.each(['成功','失败'] as const)('旧账号刷新月报%s不写回新页面',async kind=>{
 let resolve!:(v:{count:number;period:string;message:string})=>void;let reject!:(e:Error)=>void;vi.mocked(schedulingApi.generateMonthlyReport).mockImplementation(()=>new Promise((a,b)=>{resolve=a;reject=b}))
 const r=render(view('report',calculator));await screen.findByText('合成月报');fireEvent.click(screen.getByRole('button',{name:/生成\/刷新月报/}));await waitFor(()=>expect(schedulingApi.generateMonthlyReport).toHaveBeenCalledTimes(1));r.rerender(view('report',reader));await screen.findByText('合成月报')
 await act(async()=>{if(kind==='成功')resolve({count:1,period:'2026-11',message:'旧月报刷新结果'});else reject(new Error('旧月报刷新结果'))});expect(screen.queryByText('旧月报刷新结果')).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:/生成\/刷新月报/})).not.toBeInTheDocument()
})

const skippedReceipt = {computed_days: 1, message:'已重算1条；跳过1位已锁定员工', skipped_locked_employees:[
 {employee_id:1,employee_no:'LOCK001',employee_name:'保留考勤员工',locked_periods:[{start_date:'2026-11-01',end_date:'2026-11-30',reason:'已锁定'}]},
]}
it.each([true,false])('锁定核定汇总与原月报分开说明，原月报存在：%s',async(stored)=>{
 vi.mocked(schedulingApi.monthlyReport).mockResolvedValue({period:'2026-11',items:[{...monthRow,
   actual_days:7.5,uses_daily_closing:true,stored_summary_available:stored,
   attendance_result:{actual_days:0.1,late_minutes:0,early_leave_minutes:0,absent_days:0.875,missing_punch_days:1}}]})
 render(view('report',reader));await screen.findByText('按锁定核定的日报汇总')
 expect(screen.getByText('0.1')).toBeInTheDocument()
 expect(screen.queryByText('已按当前资料刷新')).not.toBeInTheDocument()
 expect(screen.getByText(stored?'7.5':'未保存过月报')).toBeInTheDocument()
 expect(schedulingApi.generateMonthlyReport).not.toHaveBeenCalled()
})
it('批量重算明确显示跳过名单和保留说明，切月后清除',async()=>{
 vi.mocked(schedulingApi.recalculate).mockResolvedValue(skippedReceipt as never)
 render(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());fireEvent.click(recalcButton()!)
 const dialog=await screen.findByRole('dialog');expect(within(dialog).getByText(/整人跳过/)).toBeInTheDocument()
 fireEvent.click(within(dialog).getByRole('button',{name:'开始重算'}))
 await screen.findByText('保留考勤员工');expect(screen.getByText('LOCK001')).toBeInTheDocument();expect(screen.getByText(/管理员已调整的结果/)).toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/下\s*月/}));await waitFor(()=>expect(screen.queryByText('保留考勤员工')).not.toBeInTheDocument())
})
it.each(['切换月份','切换账号'])('旧重算名单不会带入%s后的页面',async kind=>{
 let finish!:(v:typeof skippedReceipt)=>void
 vi.mocked(schedulingApi.recalculate).mockImplementation(()=>new Promise(resolve=>{finish=resolve as typeof finish}))
 const r=render(view('workbench',calculator));await waitFor(()=>expect(recalcButton()).toBeEnabled());fireEvent.click(recalcButton()!)
 fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'开始重算'}));await waitFor(()=>expect(schedulingApi.recalculate).toHaveBeenCalled())
 if(kind==='切换月份')fireEvent.click(screen.getByRole('button',{name:/下\s*月/}));else r.rerender(view('workbench',{...calculator,user_id:2}))
 await act(async()=>finish(skippedReceipt));expect(screen.queryByText('保留考勤员工')).not.toBeInTheDocument()
})
