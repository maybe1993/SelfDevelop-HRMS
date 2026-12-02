import { App, ConfigProvider, Form } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import RbacPage from '../pages/RbacPage'
import DepartmentsPage from '../pages/DepartmentsPage'
import { api, type CurrentUser } from '../api/client'

const user: CurrentUser={user_id:41,username:'原合成经办',employee_id:1,data_scope_unrestricted:true,roles:['custom'],permissions:['system:rbac','department:read','department:create']}
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it.each([
 {label:'角色',Page:RbacPage,open:/新增角色/,path:'/v1/rbac/roles'},
 {label:'部门',Page:DepartmentsPage,open:/新建部门/,path:'/v1/departments'},
].flatMap(item=>[false,true].map(switchAccount=>({...item,switchAccount}))))('$label 表单等待核对期间切换账号：$switchAccount',async ({Page,open,path,switchAccount})=>{
 const view=(who=user)=><ConfigProvider locale={zhCN}><App><Page user={who}/></App></ConfigProvider>
 let finish!: (values: Record<string,unknown>)=>void
 const pending=new Promise<Record<string,unknown>>(resolve=>{finish=resolve})
 const original=Form.useForm
 const validation=vi.fn(()=>pending)
 vi.spyOn(Form,'useForm').mockImplementation(form=>{
  const result=original(form)
  vi.spyOn(result[0],'validateFields').mockImplementation(validation as never)
  return result
 })
 vi.spyOn(api,'get').mockResolvedValue([] as never)
 vi.spyOn(api,'post').mockResolvedValue({message:'已保存'} as never)
 const rendered=render(view())
 fireEvent.click((await screen.findAllByRole('button',{name:open},{timeout:90000}))[0]!)
 const dialog=screen.getByRole('dialog')
 fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
 expect(validation).toHaveBeenCalled()
 expect(api.post).not.toHaveBeenCalled()
 if(switchAccount)rendered.rerender(view({...user,user_id:42,username:'另一合成经办'}))
 await act(async()=>{finish({code:'test_pending',name:'合成待核对角色',data_scope_type:'self'});await pending})
 if(switchAccount){
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
 }else{
  expect(api.post).toHaveBeenCalledWith(path,expect.objectContaining({code:'test_pending'}))
 }
})
