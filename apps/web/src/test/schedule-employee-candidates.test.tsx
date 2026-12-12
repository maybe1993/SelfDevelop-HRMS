import { attendanceOptionsApi } from '../api/attendanceOptions'
import { candidateApi } from '../api/employeeCandidates'
import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { overtimeRuleTestManager } from './attendanceTestRender'
import SchedulePage from '../pages/SchedulePage'
import OvertimeRulePage from '../pages/OvertimeRulePage'
import { scheduleApi } from '../api/schedule'
import { hrApi, type RosterItem } from '../api/hr'
import { orgApi } from '../api/client'
import { schedulingApi } from '../api/scheduling'
vi.mock('../components/RuleVersionPanel',()=>({RuleVersionPanel:({employees}:{employees:{id:number;name:string}[]})=><div data-testid="version-people">{employees.map(e=>e.name).join(',')}</div>}))
vi.mock('../components/AttendanceCapabilityNotice',()=>({AttendanceCapabilityNotice:()=>null}))
vi.mock('../components/SchedulePeriodWarnings',()=>({SchedulePeriodWarnings:()=>null}))
vi.mock('../components/ScheduleWeeklyWarnings',()=>({ScheduleWeeklyWarnings:()=>null}))
// 仅核对页面数据绑定与操作门槛；真实Select搜索和选人另以Safari验证。
vi.mock('antd',async()=>{
 const actual=await vi.importActual<typeof import('antd')>('antd')
 return {...actual,Table:()=>null,Select:(p:{id?:string;disabled?:boolean;mode?:string;value?:number|number[]|string;onChange?:(v:unknown)=>void;options?:{value:number|string;label:string}[]})=><select id={p.id} disabled={p.disabled} multiple={p.mode==='multiple'} value={Array.isArray(p.value)?p.value.map(String):p.value??(p.mode==='multiple'?[]:'')} onChange={e=>p.onChange?.(p.mode==='multiple'?Array.from(e.target.selectedOptions).map(o=>Number(o.value)):e.target.value)}><option value="">请选择</option>{p.options?.map(o=><option key={o.value} value={o.value}>{o.label}</option>)}</select>}
})
const people=(start:number,count:number):RosterItem[]=>Array.from({length:count},(_,i)=>({id:start+i,employee_no:`E${start+i}`,name:start+i===201?'末位员工':'合成员工'} as RosterItem))
const open=(kind:'schedule'|'rule')=>render(<App>{kind==='schedule'?<SchedulePage user={{user_id:1,username:'writer',employee_id:null,roles:[],permissions:['leave:read','leave:write','attendance:read','attendance:write']}}/>:<OvertimeRulePage user={overtimeRuleTestManager}/>}</App>)
beforeEach(()=>{
 vi.spyOn(attendanceOptionsApi,'load').mockResolvedValue({departments:[],positions:[]})
 vi.spyOn(candidateApi,'list').mockImplementation(async p=>({total:201,items:p.page===1?people(1,200):people(201,1)}))
 vi.spyOn(scheduleApi,'listSchedule').mockResolvedValue({items:[]});vi.spyOn(scheduleApi,'shifts').mockResolvedValue([]);vi.spyOn(scheduleApi,'leaves').mockResolvedValue({items:[],total:0})
 vi.spyOn(schedulingApi,'overtimeRules').mockResolvedValue([]);vi.spyOn(orgApi,'listDepartments').mockResolvedValue([]);vi.spyOn(hrApi,'listPositions').mockResolvedValue([])
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it('排班接口保留工号姓名并完整读取第201名，后续页错误不返回部分名单',async()=>{
 const r=await scheduleApi.employees();expect(r.total).toBe(201);expect(r.items[200]).toMatchObject({id:201,name:'末位员工',employee_no:'E201'})
 vi.mocked(candidateApi.list).mockImplementation(async p=>{if(p.page===2)throw new Error('offline');return {total:201,items:people(1,200)}})
 await expect(scheduleApi.employees()).rejects.toThrow('offline')
})
it('批量和循环排班均包含第201名，第二页失败清除入口，重试恢复',async()=>{
 open('schedule');fireEvent.click(await screen.findByRole('button',{name:/批量排班/}));expect(screen.getByRole('option',{name:'E201 末位员工'})).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}))
 fireEvent.click(screen.getByRole('button',{name:'倒班循环排班'}));expect(screen.getByRole('option',{name:'E201 末位员工'})).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}))
 vi.mocked(candidateApi.list).mockImplementation(async p=>{if(p.page===2)throw new Error('offline');return {total:201,items:people(1,200)}})
 fireEvent.click(screen.getByRole('button',{name:/刷新/}));await screen.findByText('加载失败');expect(screen.queryByRole('button',{name:/批量排班/})).not.toBeInTheDocument()
 vi.mocked(candidateApi.list).mockImplementation(async p=>({total:201,items:p.page===1?people(1,200):people(201,1)}));fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));expect(await screen.findByRole('button',{name:/批量排班/})).toBeEnabled()
})
it('代录请假名单失败禁保存，不留上次名单，重试完整恢复',async()=>{
 open('schedule');await screen.findByRole('button',{name:/批量排班/});fireEvent.click(screen.getByText('请假记录'));fireEvent.click(await screen.findByRole('button',{name:/代录请假/}));await screen.findByRole('option',{name:'E201 末位员工'});fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}))
 vi.mocked(candidateApi.list).mockRejectedValue(new Error('offline'));fireEvent.click(screen.getByRole('button',{name:/代录请假/}));await screen.findByText('加载失败');expect(screen.getByRole('button',{name:/保\s*存/})).toBeDisabled();expect(screen.queryByRole('option',{name:'E201 末位员工'})).not.toBeInTheDocument()
 vi.mocked(candidateApi.list).mockImplementation(async p=>({total:201,items:p.page===1?people(1,200):people(201,1)}));fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByRole('option',{name:'E201 末位员工'});expect(screen.getByRole('button',{name:/保\s*存/})).toBeDisabled()
 vi.spyOn(scheduleApi,'leaveOptions').mockResolvedValue({items:[{key:'study',name:'学习假'}]})
 fireEvent.change(screen.getByLabelText('员工'),{target:{value:'201'}});await screen.findByRole('option',{name:'学习假'});fireEvent.change(screen.getByLabelText('假别'),{target:{value:'study'}})
 await waitFor(()=>expect(screen.getByRole('button',{name:/保\s*存/})).toBeEnabled())
})
it('加班规则按员工和版本核对均包含第201名，失败后不保留名单或开放保存',async()=>{
 open('rule');await screen.findByText(/末位员工（E201）/);fireEvent.click(screen.getByRole('button',{name:/新增规则/}));fireEvent.change(screen.getByLabelText('适用范围'),{target:{value:'employee'}});expect(screen.getByRole('option',{name:'末位员工（E201）'})).toBeInTheDocument();fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}))
 vi.mocked(candidateApi.list).mockRejectedValue(new Error('offline'));fireEvent.click(screen.getByRole('button',{name:/刷新/}));await screen.findByText('加载失败');expect(screen.getByRole('button',{name:/新增规则/})).toBeDisabled();expect(screen.queryByTestId('version-people')).not.toBeInTheDocument()
 vi.mocked(candidateApi.list).mockImplementation(async p=>({total:201,items:p.page===1?people(1,200):people(201,1)}));fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByText(/末位员工（E201）/);expect(screen.getByRole('button',{name:/新增规则/})).toBeEnabled()
})
it.each(['success','failure'])('关闭代录后旧名单请求%s不得重新打开表单',async kind=>{
 let finish!:(r:{total:number;items:RosterItem[]})=>void;let fail!:(e:Error)=>void
 open('schedule');await screen.findByRole('button',{name:/批量排班/});fireEvent.click(screen.getByText('请假记录'));await screen.findByRole('button',{name:/代录请假/});vi.mocked(candidateApi.list).mockImplementationOnce(()=>new Promise((resolve,reject)=>{finish=resolve;fail=reject}))
 fireEvent.click(screen.getByRole('button',{name:/代录请假/}));fireEvent.click(screen.getByRole('button',{name:/Cancel|取\s*消/}));await act(async()=>{if(kind==='success')finish({total:0,items:[]});else fail(new Error('old error'))});expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(screen.queryByText('加载失败')).not.toBeInTheDocument()
})
it('保存第201名员工规则时保留未打开设置页的默认参数',async()=>{
 const create=vi.spyOn(schedulingApi,'createOvertimeRule').mockResolvedValue({id:1,message:'saved'})
 open('rule');await screen.findByText(/末位员工（E201）/);fireEvent.click(screen.getByRole('button',{name:/新增规则/}))
 fireEvent.change(screen.getByLabelText('编码'),{target:{value:'test_people'}});fireEvent.change(screen.getByLabelText('规则名称'),{target:{value:'末位员工规则'}})
 fireEvent.change(screen.getByLabelText('适用范围'),{target:{value:'employee'}})
 const select=screen.getByLabelText('范围对象（规则存档必须选择）') as HTMLSelectElement;select.options[201].selected=true;fireEvent.change(select)
 fireEvent.click(screen.getByRole('button',{name:/保\s*存/}));await waitFor(()=>expect(create).toHaveBeenCalled())
 expect(create.mock.calls[0][0]).toMatchObject({scope_type:'employee',scope_values:[201],min_minutes:30,round_minutes:30,step_minutes:30,judge_mode:'approval_only',rest_deduct_mode:'none'})
})
