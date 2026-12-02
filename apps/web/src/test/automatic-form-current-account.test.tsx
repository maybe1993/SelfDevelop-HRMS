import { App, ConfigProvider, Form } from 'antd'
import type { FormInstance } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { act, cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import PayrollPage from '../pages/PayrollPage'
import ContractManagePage from '../pages/ContractManagePage'
import { api, type CurrentUser } from '../api/client'

const user: CurrentUser={user_id:51,username:'原合成经办',employee_id:1,roles:['custom'],permissions:['payroll:read','payroll:write','employee:read','employee:write'],field_visibility:{'payroll:view_amount':{payroll:'visible'}}}
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it.each([
 {label:'工资方案',Page:PayrollPage,open:/新建方案/,title:'新建薪资方案',path:'/v1/payroll/schemes',expected:{code:'AUTO-PENDING'}},
 {label:'合同',Page:ContractManagePage,open:/新建合同/,title:'新建合同（初签/新签协议）',path:'/v1/hr/contracts?employee_id=1',expected:{contract_no:'DEMO-PENDING'}},
].flatMap(item=>[false,true].map(switchAccount=>({...item,switchAccount}))))('$label 自动核对期间切换账号：$switchAccount',async ({Page,open,title,path,expected,switchAccount})=>{
 const view=(who=user)=><ConfigProvider locale={zhCN}><App><Page user={who}/></App></ConfigProvider>
 let finish!:()=>void
 const pending=new Promise<void>(resolve=>{finish=resolve})
 const validation=vi.fn(()=>pending)
 const Item=Form.Item
 vi.spyOn(Form,'Item').mockImplementation(props=><Item {...props} rules={[...(props.rules??[]),{validator:validation}]}/>)
 const original=Form.useForm
 const forms=new Set<FormInstance>()
 vi.spyOn(Form,'useForm').mockImplementation(form=>{const result=original(form);forms.add(result[0]);return result})
 vi.spyOn(api,'get').mockImplementation(async path=>{
  if(path.startsWith('/v1/hr/contracts?'))return {total:0,items:[]} as never
  if(path.startsWith('/v1/staff-options/contract?'))return {total:1,items:[{id:1,employee_no:'E1',name:'合成合同员工',status:'active'}]} as never
  return [] as never
 })
 vi.spyOn(api,'post').mockResolvedValue({id:1,message:'已保存'} as never)
 const rendered=render(view())
 fireEvent.click((await screen.findAllByRole('button',{name:open},{timeout:90000}))[0]!)
 const dialog=screen.getByRole('dialog',{name:title})
 await waitFor(()=>expect(within(dialog).getByRole('button',{name:/创\s*建/})).toBeEnabled(),{timeout:90000})
 act(()=>{forms.forEach(form=>form.setFieldsValue({code:'AUTO-PENDING',name:'合成待核对方案',effective_from:dayjs('2026-11-30'),employee_id:1,contract_no:'DEMO-PENDING',start_date:dayjs('2026-11-30'),end_date:dayjs('2027-11-29')}))})
 fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
 await waitFor(()=>expect(validation).toHaveBeenCalled(),{timeout:90000})
 expect(api.post).not.toHaveBeenCalled()
 if(switchAccount)rendered.rerender(view({...user,user_id:52,username:'另一合成经办'}))
 await act(async()=>{finish();await pending})
 if(switchAccount){
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
 }else{
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith(path,expect.objectContaining(expected)),{timeout:90000})
 }
})
