import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import RbacPage from '../pages/RbacPage'
import { api, ApiError, type CurrentUser } from '../api/client'

const admin:CurrentUser={user_id:1,username:'合成角色管理员',employee_id:1,roles:['custom'],permissions:['system:rbac']}
const original={'payroll:view_amount':{payroll:'visible'},'employee:view_contact':{personnel:'masked'}}
let policy:Record<string,Record<string,string>>
let failCatalog=false
let showAccount=false
let roleToken='a'.repeat(64)
const catalog=[
 {code:'payroll:view_amount',name:'工资金额',contexts:{payroll:'工资页面',approval:'审批表单'},modes:['hidden','visible']},
 {code:'employee:view_contact',name:'联系方式',contexts:{personnel:'人员资料'},modes:['hidden','masked','visible']},
]
const view=(who:CurrentUser=admin)=><ConfigProvider locale={zhCN}><App><RbacPage user={who}/></App></ConfigProvider>
beforeEach(()=>{
 policy=JSON.parse(JSON.stringify(original));failCatalog=false;showAccount=false;roleToken='a'.repeat(64)
 vi.spyOn(api,'get').mockImplementation(async path=>{
  if(path==='/v1/rbac/field-visibility-catalog'){
   if(failCatalog)throw new ApiError(503,{code:'DISPLAY_OPTIONS_UNAVAILABLE',message:'显示选项读取失败，请关闭后重试。'})
   return catalog as never
  }
  if(path==='/v1/rbac/roles')return [{id:3,name:'合成旧角色',code:'legacy',status:'active',is_super:false,
   configuration_token:roleToken,data_scope_type:'self',department_ids:[],user_count:1,permission_codes:['payroll:read'],field_visibility:policy}] as never
  if(path.startsWith('/v1/rbac/users?'))return {total:showAccount?1:0,items:showAccount?[{id:8,username:'合成账号',display_name:'合成显示名',employee_id:7,employee_no:'E7',employee_name:'合成人员',status:'active',must_change_password:false,last_login_at:null,configuration_token:'c'.repeat(64),roles:[{id:3,name:'合成旧角色',code:'legacy',is_super:false}]}]:[]} as never
  if(path.startsWith('/v1/rbac/employees?'))return {total:1,items:[{id:7,employee_no:'E7',name:'合成人员'}]} as never
  return [] as never
 })
 vi.spyOn(api,'patch').mockResolvedValue({message:'已保存'} as never)
 vi.spyOn(api,'post').mockResolvedValue({message:'已创建',id:4} as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
async function open(){
 fireEvent.click(await screen.findByRole('button',{name:'设置显示内容'},{timeout:90000}))
 return await screen.findByRole('combobox',{name:'工资金额：工资页面'},{timeout:90000})
}
it('旧角色保留完整和部分显示，遗漏入口隐藏；单独保存不覆盖功能和员工范围',async()=>{
 render(view());await open()
 const dialog=screen.getByRole('dialog')
 expect(within(dialog).getByRole('combobox',{name:'工资金额：工资页面'}).closest('.ant-select')).toHaveTextContent('完整显示')
 expect(within(dialog).getByRole('combobox',{name:'联系方式：人员资料'}).closest('.ant-select')).toHaveTextContent('部分显示')
 expect(within(dialog).getByRole('combobox',{name:'工资金额：审批表单'}).closest('.ant-select')).toHaveTextContent('隐藏')
 fireEvent.click(within(dialog).getByRole('button',{name:'保存显示设置'}))
 await waitFor(()=>expect(api.patch).toHaveBeenCalledWith('/v1/rbac/roles/3',{
  field_visibility:original,expected_field_visibility:original,expected_configuration_token:'a'.repeat(64)}),{timeout:90000})
 expect(vi.mocked(api.patch).mock.calls[0]![1]).not.toHaveProperty('permission_codes')
 expect(vi.mocked(api.patch).mock.calls[0]![1]).not.toHaveProperty('data_scope_type')
})
it('新建角色默认隐藏，不把功能勾选转成金额显示',async()=>{
 render(view());fireEvent.click(await screen.findByRole('button',{name:/新增角色/},{timeout:90000}))
 expect(await screen.findByText('新角色的敏感内容默认隐藏')).toBeInTheDocument()
 const dialog=screen.getByRole('dialog')
 fireEvent.change(within(dialog).getByPlaceholderText('如 workshop_manager'),{target:{value:'new_role'}})
 fireEvent.change(within(dialog).getByPlaceholderText('如 车间主任'),{target:{value:'合成新角色'}})
 fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/rbac/roles',expect.objectContaining({code:'new_role',permission_codes:[]})),{timeout:90000})
 expect(vi.mocked(api.post).mock.calls[0]![1]).not.toHaveProperty('field_visibility')
})
it('新增角色可以按中文名称搜索并选择功能权限',async()=>{
 const previous=vi.mocked(api.get).getMockImplementation()!
 vi.mocked(api.get).mockImplementation(async path=>path==='/v1/rbac/permissions'
  ? [{code:'payroll:read',name:'查看薪资',group:'薪资'}, {code:'employee:read',name:'查看员工',group:'人事'}] as never
  : previous(path))
 render(view());fireEvent.click(await screen.findByRole('button',{name:/新增角色/},{timeout:90000}))
 const dialog=screen.getByRole('dialog')
 const input=within(dialog).getByRole('combobox',{name:'初始功能权限'})
 fireEvent.mouseDown(input);fireEvent.change(input,{target:{value:'查看薪资'}})
 const option=await screen.findByText('薪资 / 查看薪资',{}, {timeout:90000})
 expect(screen.queryByText('人事 / 查看员工')).not.toBeInTheDocument()
 fireEvent.click(option)
 fireEvent.change(within(dialog).getByPlaceholderText('如 workshop_manager'),{target:{value:'chinese_search'}})
 fireEvent.change(within(dialog).getByPlaceholderText('如 车间主任'),{target:{value:'中文搜索核对'}})
 fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/rbac/roles',expect.objectContaining({permission_codes:['payroll:read']})),{timeout:90000})
})
it('显示选项读取失败时不允许保存空设置',async()=>{
 failCatalog=true;render(view());fireEvent.click(await screen.findByRole('button',{name:'设置显示内容'},{timeout:90000}))
 await screen.findByText('显示选项读取失败，请关闭后重试。',{}, {timeout:90000})
 expect(screen.getByRole('button',{name:'保存显示设置'})).toBeDisabled();expect(api.patch).not.toHaveBeenCalled()
})
it('另一管理员已保存时保留提示并停止再次提交旧表单',async()=>{
 vi.mocked(api.patch).mockRejectedValue(new ApiError(409,{code:'ROLE_DISPLAY_CHANGED',message:'显示设置已变化或未读完整，请重新打开后核对再保存'}))
 render(view());await open();fireEvent.click(screen.getByRole('button',{name:'保存显示设置'}))
 await screen.findByText('显示设置已变化或未读完整，请重新打开后核对再保存',{}, {timeout:90000})
 expect(screen.getByRole('button',{name:'保存显示设置'})).toBeDisabled()
 expect(api.patch).toHaveBeenCalledTimes(1)
})
it('撤去角色维护权限立即关闭旧显示表单，恢复后不自动打开',async()=>{
 const result=render(view());await open();result.rerender(view({...admin,permissions:[]}))
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000})
 result.rerender(view());await screen.findByRole('button',{name:'设置显示内容'},{timeout:90000})
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.patch).not.toHaveBeenCalled()
})

it('功能和范围旧表单拒绝后，必须明确重新读取角色才采用新设置',async()=>{
 vi.mocked(api.patch).mockRejectedValueOnce(new Error('角色设置已变化或未读完整，请重新读取后核对再保存'))
 render(view());fireEvent.click(await screen.findByRole('button',{name:/保\s*存$/},{timeout:90000}))
 await waitFor(()=>expect(api.patch).toHaveBeenCalledWith('/v1/rbac/roles/3',expect.objectContaining({expected_configuration_token:'a'.repeat(64)})),{timeout:90000})
 await screen.findByText('角色设置已变化或未读完整，请重新读取后核对再保存',{}, {timeout:90000})
 roleToken='b'.repeat(64);fireEvent.click(screen.getByRole('button',{name:/重新读取角色/}))
 fireEvent.click(await screen.findByRole('button',{name:/保\s*存$/},{timeout:90000}))
 await waitFor(()=>expect(api.patch).toHaveBeenLastCalledWith('/v1/rbac/roles/3',expect.objectContaining({expected_configuration_token:'b'.repeat(64)})),{timeout:90000})
})

async function editSampleAccount(){
 const row=(await screen.findByText('合成账号',{exact:true},{timeout:90000})).closest('tr')
 if(!row) throw new Error('没有找到合成账号所在行')
 fireEvent.click(within(row).getByRole('button',{name:/编\s*辑/}))
 const title=await screen.findByText('编辑账号：合成账号',{exact:true},{timeout:90000})
 const dialog=title.closest<HTMLElement>('[role="dialog"]')
 if(!dialog) throw new Error('编辑账号弹窗未打开')
 return dialog
}
async function openAccount(){
 showAccount=true;render(view())
 fireEvent.click(await screen.findByRole('tab',{name:'用户账号'},{timeout:90000}))
 return editSampleAccount()
}
it('修改账号时重新读取账号，保持原角色，仅清除员工关联须明确提交',async()=>{
 const dialog=await openAccount()
 expect(api.get).toHaveBeenCalledWith('/v1/rbac/users?user_id=8')
 const employee=within(dialog).getByRole('combobox',{name:'关联员工'}).closest('.ant-select')!
 const clear=employee.querySelector('.ant-select-clear');expect(clear).not.toBeNull()
 fireEvent.mouseDown(clear!);fireEvent.click(clear!)
 fireEvent.click(within(dialog).getByRole('button',{name:/保\s*存$/}))
 await waitFor(()=>expect(api.patch).toHaveBeenCalledWith('/v1/rbac/users/8',expect.objectContaining({
  expected_configuration_token:'c'.repeat(64),employee_id:null,clear_employee:true})),{timeout:90000})
 expect(vi.mocked(api.patch).mock.calls[0]![1]).not.toHaveProperty('role_ids')
})
it('账号已被别人修改时显示核对提示，不自动重新提交旧表单',async()=>{
 vi.mocked(api.patch).mockRejectedValue(new Error('账号设置已变化或未读完整，请重新打开后核对再保存'))
 const dialog=await openAccount();fireEvent.click(within(dialog).getByRole('button',{name:/保\s*存$/}))
 await screen.findByText('账号设置已变化或未读完整，请重新打开后核对再保存',{}, {timeout:90000})
 expect(api.patch).toHaveBeenCalledTimes(1);expect(screen.getByRole('dialog')).toBeInTheDocument()
})

it('原设置核对信息缺失时明确说明资料未读完整，不误报网络故障',async()=>{
 roleToken='';render(view())
 fireEvent.click(await screen.findByRole('button',{name:'设置显示内容'},{timeout:90000}))
 await screen.findByText('角色显示设置未读完整，请关闭后重新打开。',{}, {timeout:90000})
 expect(screen.queryByText('加载失败，请检查网络后重试')).not.toBeInTheDocument()
 expect(screen.getByRole('button',{name:'保存显示设置'})).toBeDisabled();expect(api.patch).not.toHaveBeenCalled()
})
it('取消重置密码后重新打开账号，清除未保存的口令',async()=>{
 const dialog=await openAccount()
 fireEvent.change(within(dialog).getByPlaceholderText('留空表示不修改密码'),{target:{value:'isolated-unsaved-test-value'}})
 fireEvent.click(within(dialog).getByRole('button',{name:/取\s*消/}))
 await waitFor(()=>expect(dialog).not.toBeInTheDocument(),{timeout:90000})
 const reopened=await editSampleAccount()
 expect(within(reopened).getByPlaceholderText('留空表示不修改密码')).toHaveValue('')
 expect(api.patch).not.toHaveBeenCalled()
})
