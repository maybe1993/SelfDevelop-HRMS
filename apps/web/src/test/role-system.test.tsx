import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import type { ComponentType } from 'react'
import { api, type CurrentUser } from '../api/client'
import { canAccess } from '../utils/role-access'
import HrRosterPage from '../pages/HrRosterPage'
import ContractManagePage from '../pages/ContractManagePage'
import PayrollPage from '../pages/PayrollPage'
import InsurancePage from '../pages/InsurancePage'
import TrainingPage from '../pages/TrainingPage'
import FlowConfigPage from '../pages/FlowConfigPage'
import RbacPage from '../pages/RbacPage'
import { AppShell } from '../components/AppShell'
const user=(permissions:string[], extra:Partial<CurrentUser>={}):CurrentUser=>({user_id:9,username:'隔离账号',employee_id:1,roles:['custom_role'],permissions,field_visibility:{'payroll:view_amount':{payroll:'visible'},'employee:view_dates':{personnel:'visible'},'employee:view_contact':{personnel:'visible'},'employee:view_other_sensitive':{personnel:'visible'}},...extra})
const modules:[ComponentType<{user?:CurrentUser|null}>,string,string,string][]=[
 [HrRosterPage,'employee:read','employee:write','办理入职'],[ContractManagePage,'employee:read','employee:write','新建合同'],
 [PayrollPage,'payroll:read','payroll:write','新建方案'],[InsurancePage,'insurance:read','insurance:write','新建参保地政策'],
 [TrainingPage,'training:read','training:write','新建课程'],[FlowConfigPage,'flow:read','flow:write','新建流程模板'],
]
const wrap=(Page:ComponentType<{user?:CurrentUser|null}>,who?:CurrentUser|null)=><App><Page user={who}/></App>
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>{
  if(path.startsWith('/v1/employees?') || path.startsWith('/v1/staff-options/') || path.startsWith('/v1/hr/roster') || path.startsWith('/v1/hr/contracts?') || path.startsWith('/v1/rbac/users?') || path.startsWith('/v1/rbac/employees?'))return {total:0,items:[]} as never
  return [] as never
 })
 vi.spyOn(api,'post').mockResolvedValue([] as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it.each(modules)('%s只读保留查看、隐藏全部维护入口',async(Page,read)=>{
 render(wrap(Page,user([read])));await waitFor(()=>expect(api.get).toHaveBeenCalled())
 await waitFor(()=>expect(screen.queryByTestId('loading-skeleton')).not.toBeInTheDocument())
 expect(screen.queryAllByRole('button',{name:/新建|新增|创建|录入|办理入职|发布|保存|删除|编辑|试算|锁定|组卷|报名/})).toHaveLength(0)
 if(Page!==InsurancePage)expect(api.post).not.toHaveBeenCalled()
})
it.each(modules)('%s自定义角色按功能开放入口',async(Page,read,write)=>{
 render(wrap(Page,user([read,write])));await waitFor(()=>expect(api.get).toHaveBeenCalled())
 await waitFor(()=>expect(screen.queryAllByRole('button',{name:/新建|新增|创建|录入|办理入职/}).length).toBeGreaterThan(0))
})
it.each(modules)('%s无账号不能读取资料',async(Page)=>{
 render(wrap(Page));expect(screen.getByTestId('forbidden-state')).toBeInTheDocument();expect(api.get).not.toHaveBeenCalled()
})
it.each(modules)('%s撤去权限或换账号后旧表单关闭',async(Page,read,write)=>{
 const writer=user([read,write]);const r=render(wrap(Page,writer))
 const button=await waitFor(()=>{const b=screen.getAllByRole('button',{name:/新建|新增|创建|录入|办理入职/})[0];expect(b).toBeDefined();return b})
 fireEvent.click(button);await screen.findByRole('dialog')
 r.rerender(wrap(Page,user([read])));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 r.rerender(wrap(Page,writer));await waitFor(()=>expect(screen.queryAllByRole('button',{name:/新建|新增|创建|录入|办理入职/}).length).toBeGreaterThan(0));expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
 expect(api.post).not.toHaveBeenCalledWith(expect.stringMatching(/create|schemes|courses|templates/),expect.anything())
})
it('角色名称不授予管理员权限，服务器明确身份才授予',()=>{
 for(const role of ['super_admin','system_admin','custom_role'])expect(canAccess(user([],{roles:[role]}),'system:rbac')).toBe(false)
 expect(canAccess(user([],{roles:['任意名称'],is_super:true}),'system:rbac')).toBe(true)
 expect(canAccess(undefined,'employee:read')).toBe(false)
})
it('菜单按配置显示，自定义角色与新用户不依赖固定名称',()=>{
 render(<MemoryRouter><AppShell user={user(['insurance:read','training:read'])} onLogout={()=>{}}>内容</AppShell></MemoryRouter>)
 expect(screen.getByText('薪资管理')).toBeInTheDocument();expect(screen.queryByText('人事管理')).not.toBeInTheDocument();expect(screen.queryByText('角色权限')).not.toBeInTheDocument()
})
it('无角色管理权限时账号页不读取或显示管理入口',()=>{
 render(wrap(RbacPage,user(['employee:read'])));expect(screen.getByTestId('forbidden-state')).toBeInTheDocument();expect(api.get).not.toHaveBeenCalled()
})
it('仅角色管理员可以读取独立人员和部门选项，无须额外人事权限',async()=>{
 render(wrap(RbacPage,user(['system:rbac'])));await screen.findByText('角色与权限')
 await waitFor(()=>expect(api.get).toHaveBeenCalledWith('/v1/rbac/departments'))
 expect(api.get).not.toHaveBeenCalledWith('/v1/departments')
})
it.each([['payroll:write',false,false],['payroll:calculate',true,false],['payroll:lock',false,true]] as const)('薪资方案、试算和锁定分别授权：%s',async(permission,calculate,lock)=>{
 vi.mocked(api.get).mockImplementation(async path=>{
  if(path==='/v1/payroll/schemes')return [{id:1,code:'demo',name:'隔离方案',version:'v1',status:'published',effective_from:'2026-01-01'}] as never
  if(path.startsWith('/v1/payroll/tasks'))return [{id:8,whole_task_visible:true,period:'2026-11',status:'calculated',employee_count:1,total_net:'100',total_tax:'0'}] as never
  if(path.startsWith('/v1/staff-options/payroll'))return {total:1,items:[{id:9,employee_no:'E9',name:'可见员工'}]} as never
  return [] as never
 })
 render(wrap(PayrollPage,user(['payroll:read',permission])))
 await screen.findByText('方案：隔离方案',{}, {timeout:10000})
 await waitFor(()=>expect(!!screen.queryByRole('button',{name:/试算 2026/})).toBe(calculate))
 expect(!!screen.queryByRole('button',{name:/^锁\s*定$/})).toBe(lock)
 if(calculate)expect(screen.getByRole('button',{name:/试算 2026/})).toBeDisabled()
})
it('只读流程可查看，设计器不显示插入节点、编辑表单或保存入口',async()=>{
 vi.mocked(api.get).mockImplementation(async path=>{
  if(path==='/v1/flow/templates')return [{id:1,business_type:'leave',business_type_label:'请假',name:'隔离流程',status:'draft',current_version:1,node_count:1,updated_at:null}] as never
  if(path==='/v1/flow/templates/1')return {id:1,name:'隔离流程',status:'draft',definition:{nodes:[{id:'a',type:'approval',name:'直属上级审批',approver_rule:{type:'direct_manager'}}]},versions:[]} as never
  return [] as never
 })
 render(wrap(FlowConfigPage,user(['flow:read'])))
 fireEvent.click(await screen.findByRole('button',{name:/查\s*看$/}))
 await screen.findByText('直属上级审批')
 expect(screen.getByDisplayValue('隔离流程')).toHaveAttribute('readonly')
 expect(screen.queryByTitle('在此插入节点')).not.toBeInTheDocument()
 expect(screen.queryByRole('button',{name:/保存草稿|发布|添加节点/})).not.toBeInTheDocument()
 expect(api.get).not.toHaveBeenCalledWith('/v1/flow/designer-options')
 expect(screen.queryByText(/点节点编辑/)).not.toBeInTheDocument()
 expect(screen.getByText(/仅供查看审批步骤/)).toBeInTheDocument()
})

it('只读查看培训记录不请求报名选人，不显示报错或维护表单',async()=>{
 vi.mocked(api.get).mockImplementation(async path=>{
  if(path==='/v1/training/plans')return [{id:1,course_id:1,course_name:'隔离课程',title:'隔离计划',training_date:'2026-12-01',status:'published',capacity:20,enrolled:1,courses:['隔离课程']}] as never
  if(path==='/v1/training/plans/1/enrollments')return [{enrollment_id:8,employee_id:9,employee_no:'E9',employee_name:'本人合成员工',score:null}] as never
  return [] as never
 })
 render(wrap(TrainingPage,user(['training:read'])))
 fireEvent.click(await screen.findByRole('button',{name:'报名管理'}))
 await screen.findByText('本人合成员工')
 expect(screen.queryByText(/人员名单未读完整/)).not.toBeInTheDocument()
 expect(vi.mocked(api.get).mock.calls.some(([p])=>p.startsWith('/v1/staff-options/'))).toBe(false)
 expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
 expect(screen.queryByRole('button',{name:/完成.成绩|出勤|缺勤|^报\s*名$/})).not.toBeInTheDocument()
})
