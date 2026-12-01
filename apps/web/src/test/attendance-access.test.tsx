import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ComponentType } from 'react'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { api } from '../api/client'
import { attendanceTestWriter as writer, overtimeRuleTestManager } from './attendanceTestRender'
import { AttendanceLocksPanel } from '../components/AttendanceLocksPanel'
import { ScheduleOverlapPanel } from '../components/ScheduleOverlapPanel'
import { ScheduleEditWindowPanel } from '../components/ScheduleEditWindowPanel'
import { ScheduleWeekVersionPanel } from '../components/ScheduleWeekVersionPanel'
import { SchedulePeriodVersionPanel } from '../components/SchedulePeriodVersionPanel'
import { ScheduleCalendarVersionPanel } from '../components/ScheduleCalendarVersionPanel'
import { OvertimeCapVersionPanel } from '../components/OvertimeCapVersionPanel'
import { PublicOutingRuleVersionsPanel } from '../components/PublicOutingRuleVersionsPanel'
import { ExemptReviewVersionsPanel } from '../components/ExemptReviewVersionsPanel'
import { OutingExecutionPanel } from '../components/OutingExecutionPanel'
import { TripExecutionPanel } from '../components/TripExecutionPanel'
import { ExemptExecutionPanel } from '../components/ExemptExecutionPanel'
import { DayOwnershipPanel } from '../components/DayOwnershipPanel'
import { RuleVersionPanel } from '../components/RuleVersionPanel'
beforeEach(()=>{vi.spyOn(api,'get').mockImplementation(async path=>path.endsWith('/catalog')?{scenes:[],can_manage:true,can_publish:true}:[] as never);vi.spyOn(api,'post')})
afterEach(()=>{cleanup();Modal.destroyAll();vi.restoreAllMocks()})
const panels=[AttendanceLocksPanel,ScheduleOverlapPanel,ScheduleEditWindowPanel,ScheduleWeekVersionPanel,SchedulePeriodVersionPanel,ScheduleCalendarVersionPanel,OvertimeCapVersionPanel,PublicOutingRuleVersionsPanel,ExemptReviewVersionsPanel,OutingExecutionPanel,TripExecutionPanel,ExemptExecutionPanel,DayOwnershipPanel,RuleVersionPanel] as ComponentType<any>[]
it.each(panels.map((Panel,i)=>[i,Panel] as const))('只读子面板%s即使列表成功也不显示写入入口',async(_,Panel)=>{
 render(<App><AttendanceAccessProvider user={{...writer,permissions:['attendance:read']}}><Panel employees={[]} sources={[]} positions={[]} departments={[]} periods={[]} calendars={[]} candidatesReady sourceRevision="empty" /></AttendanceAccessProvider></App>)
 if (Panel === DayOwnershipPanel) await waitFor(()=>expect(api.get).toHaveBeenCalled())
 else expect(api.get).not.toHaveBeenCalled()
 expect(screen.queryAllByRole('button',{name:/保存|另存|新建|新增|创建|锁定选|添加|用于重算|暂停|启用|解锁/})).toHaveLength(0)
 expect(api.post).not.toHaveBeenCalled()
})
it.each([
 ['只读',['attendance:read'],[],false,false],
 ['仅排班维护',['attendance:write'],[],false,false],
 ['仅加班管理',['attendance:overtime_rule_manage'],[],true,false],
 ['仅重算',['attendance:calculate'],[],false,false],
 ['排班维护和重算',['attendance:write','attendance:calculate'],[],false,false],
 ['加班管理和重算',['attendance:overtime_rule_manage','attendance:calculate'],[],true,true],
 ['管理员',[],['super_admin'],true,true],
] as const)('加班规则存档权限分别核对：%s',async(_,permissions,roles,save,execute)=>{
 vi.mocked(api.get).mockResolvedValue([{id:8,name:'隔离规则存档',version:1,scope_type:'employee',effective_from:'2026-11-01',effective_to:'2026-11-30',digest:'a'.repeat(64),consumer_state:'preview_only',execution_event_id:0}])
 render(<App><AttendanceAccessProvider user={{...writer,permissions:[...permissions],roles:[...roles],is_super:roles.length > 0}}><RuleVersionPanel sources={[]} employees={[]}/></AttendanceAccessProvider></App>)
 if (save) await screen.findByText('隔离规则存档')
 else { expect(screen.queryByText('隔离规则存档')).not.toBeInTheDocument(); expect(api.get).not.toHaveBeenCalled() }
 expect(!!screen.queryByRole('button',{name:'保存规则存档'})).toBe(save)
 expect(!!screen.queryByRole('button',{name:'用于重算'})).toBe(execute)
 expect(!!screen.queryByRole('button',{name:'核对选用依据'})).toBe(save)
 expect(!!screen.queryByRole('button',{name:'刷新版本'})).toBe(save)
 expect(api.post).not.toHaveBeenCalled()
})
it('撤销重算权限关闭确认弹窗，恢复权限不沿用旧确认',async()=>{
 vi.mocked(api.get).mockResolvedValue([{id:8,name:'隔离规则存档',version:1,scope_type:'employee',effective_from:'2026-11-01',effective_to:'2026-11-30',digest:'a'.repeat(64)}])
 const view=(permissions:string[])=> <App><AttendanceAccessProvider user={{...overtimeRuleTestManager,permissions}}><RuleVersionPanel sources={[]} employees={[]}/></AttendanceAccessProvider></App>
 const r=render(view(overtimeRuleTestManager.permissions));fireEvent.click(await screen.findByRole('button',{name:'用于重算'}));await screen.findByRole('dialog')
 r.rerender(view(['attendance:write']));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 r.rerender(view(overtimeRuleTestManager.permissions));await screen.findByRole('button',{name:'用于重算'});expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
it.each([true,false,undefined])('期间锁定入口只对服务器确认的公司范围开放：%s',async(company)=>{
 render(<App><AttendanceAccessProvider user={{...writer,data_scope_unrestricted:company}}><AttendanceLocksPanel employees={[]}/></AttendanceAccessProvider></App>)
 if (company === true) await waitFor(()=>expect(api.get).toHaveBeenCalled())
 else expect(api.get).not.toHaveBeenCalled()
 expect(!!screen.queryByRole('button',{name:'锁定具体期间'})).toBe(company===true)
 expect(api.post).not.toHaveBeenCalled()
})
it('仅收窄人员范围也会关闭旧锁定表单，恢复后不沿用旧输入',async()=>{
 const view=(company:boolean)=><App><AttendanceAccessProvider user={{...writer,data_scope_unrestricted:company}}><AttendanceLocksPanel employees={[]}/></AttendanceAccessProvider></App>
 const r=render(view(true));fireEvent.click(await screen.findByRole('button',{name:'锁定具体期间'}))
 await screen.findByRole('dialog')
 fireEvent.change(screen.getByLabelText('名称'),{target:{value:'不能带回的旧表单'}})
 r.rerender(view(false));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 expect(screen.queryByRole('button',{name:'锁定具体期间'})).not.toBeInTheDocument()
 r.rerender(view(true));fireEvent.click(await screen.findByRole('button',{name:'锁定具体期间'}))
 expect(await screen.findByLabelText('名称')).toHaveValue('');expect(api.post).not.toHaveBeenCalled()
})
