import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import RbacPage from '../pages/RbacPage'
import { api, type CurrentUser } from '../api/client'

const admin:CurrentUser={user_id:1,username:'合成角色管理员',employee_id:1,roles:['custom'],permissions:['system:rbac']}
const original={'payroll:view_amount':{payroll:'visible'},'employee:view_contact':{personnel:'masked'}}
let policy:Record<string,Record<string,string>>
let failCatalog=false
const catalog=[
 {code:'payroll:view_amount',name:'工资金额',contexts:{payroll:'工资页面',approval:'审批表单'},modes:['hidden','visible']},
 {code:'employee:view_contact',name:'联系方式',contexts:{personnel:'人员资料'},modes:['hidden','masked','visible']},
]
const view=(who:CurrentUser=admin)=><App><RbacPage user={who}/></App>
beforeEach(()=>{
 policy=JSON.parse(JSON.stringify(original));failCatalog=false
 vi.spyOn(api,'get').mockImplementation(async path=>{
  if(path==='/v1/rbac/field-visibility-catalog'){
   if(failCatalog)throw new Error('显示选项读取失败，请关闭后重试。')
   return catalog as never
  }
  if(path==='/v1/rbac/roles')return [{id:3,name:'合成旧角色',code:'legacy',status:'active',is_super:false,
   data_scope_type:'self',department_ids:[],user_count:1,permission_codes:['payroll:read'],field_visibility:policy}] as never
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
  field_visibility:original,expected_field_visibility:original}),{timeout:90000})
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
it('显示选项读取失败时不允许保存空设置',async()=>{
 failCatalog=true;render(view());fireEvent.click(await screen.findByRole('button',{name:'设置显示内容'},{timeout:90000}))
 await screen.findByText('显示选项读取失败，请关闭后重试。',{}, {timeout:90000})
 expect(screen.getByRole('button',{name:'保存显示设置'})).toBeDisabled();expect(api.patch).not.toHaveBeenCalled()
})
it('另一管理员已保存时保留提示并停止再次提交旧表单',async()=>{
 vi.mocked(api.patch).mockRejectedValue(new Error('显示设置已变化或未读完整，请重新打开后核对再保存'))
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
