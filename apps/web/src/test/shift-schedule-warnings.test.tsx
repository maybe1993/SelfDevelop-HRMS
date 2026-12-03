import { App } from 'antd'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ShiftScheduleWarnings } from '../components/ShiftScheduleWarnings'
import { attendanceTestWriter } from './attendanceTestRender'
import ShiftSettingsPage from '../pages/ShiftSettingsPage'
import { schedulingApi, type ShiftWarningCheck, type Shift } from '../api/scheduling'
vi.mock('../api/scheduling', () => ({ schedulingApi: { listShifts: vi.fn(), updateShift: vi.fn() } }))
vi.mock('../components/AttendanceCapabilityNotice', () => ({ AttendanceCapabilityNotice: () => null }))
beforeEach(() => vi.resetAllMocks())
const item={kind:'period',employee_id:1,employee_name:'隔离员工',employee_no:'E002',start_date:'2026-11-26',end_date:'2026-12-25',status:'ok',known_hours:'240.00',threshold_hours:'240.00',issues:[],rule_name:'周期预警',rule_version:1}
const check:ShiftWarningCheck={scope:'visible_employees',total:1,exceeded:0,needs_review:0,truncated:false,items:[item]}
it('未返回核对结果时不能显示未超标',()=>{
 render(<ShiftScheduleWarnings result={{operation:'班次已保存'}} />)
 expect(screen.getByText(/本次排班工时预警结果无法核对/)).toBeInTheDocument()
 expect(screen.queryByText('未超标')).not.toBeInTheDocument()
})
it('没有启用版本不代表已核对',()=>{
 render(<ShiftScheduleWarnings result={{operation:'班次已保存',check:{...check,total:0,items:[]}}} />)
 expect(screen.getByText(/没有命中你可查看员工的已启用/)).toBeInTheDocument()
 expect(screen.queryByText('未超标')).not.toBeInTheDocument()
})
it('停用和缺资料显示待核对而非零工时已通过',()=>{
 render(<ShiftScheduleWarnings result={{operation:'班次已停用',check:{...check,needs_review:1,items:[{...item,status:'needs_review',known_hours:'0.00',issues:['班次已停用']}]}}} />)
 expect(screen.getByText('暂不能确认')).toBeInTheDocument()
 expect(screen.getByText('班次已停用')).toBeInTheDocument()
 expect(screen.queryByText('未超标')).not.toBeInTheDocument()
})
it('缩短共享班次后显示仍然超出的工时', () => {
 const warning = {...item, status:'exceeded', known_hours:'241.50', message:'已核对的排班净工时仍超出 1 小时 30 分钟，请核对安排'}
 render(<ShiftScheduleWarnings result={{operation:'班次已保存',check:{...check,exceeded:1,items:[warning]}}} />)
 expect(screen.getByText(/仍超出 1 小时 30 分钟/)).toBeVisible()
})
it('截断结果明确提示按月核对其他结果',()=>{
 render(<ShiftScheduleWarnings result={{operation:'班次已保存',check:{...check,total:101,truncated:true}}} />)
 expect(screen.getByText(/这里只展示前100项/)).toBeInTheDocument()
 expect(screen.getByText(/本次核对101项/)).toBeInTheDocument()
})
it('第二次保存失败后清除先前成功核对结果',async()=>{
 const shift:Shift={id:1,code:'DAY',name:'隔离白班',start_minute:540,end_minute:1080,start_day_offset:0,end_day_offset:0,standard_minutes:480,crosses_midnight:false,break_start_minute:720,break_end_minute:780,late_tolerance_minutes:0,early_tolerance_minutes:0,status:'active',shift_kind:'fixed'}
 vi.mocked(schedulingApi.listShifts).mockResolvedValue([shift])
 vi.mocked(schedulingApi.updateShift).mockResolvedValueOnce({...shift,schedule_warning_check:check}).mockRejectedValueOnce(new Error('排班期间已锁定'))
 render(<App><ShiftSettingsPage user={attendanceTestWriter} /></App>)
 fireEvent.click(await screen.findByRole('button',{name:'编辑'}))
 fireEvent.click(await screen.findByRole('button',{name:/^保\s*存$/}))
 expect(await screen.findByText('未超标')).toBeInTheDocument()
 fireEvent.click(await screen.findByRole('button',{name:'编辑'}))
 fireEvent.click(await screen.findByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(schedulingApi.updateShift).toHaveBeenCalledTimes(2))
 await waitFor(()=>expect(screen.queryByText('未超标')).not.toBeInTheDocument())
 expect(await screen.findByText('排班期间已锁定')).toBeInTheDocument()
})
