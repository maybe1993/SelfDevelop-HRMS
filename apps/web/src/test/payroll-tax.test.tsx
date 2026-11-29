import { App,ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup,fireEvent,render,screen,waitFor } from '@testing-library/react'
import { beforeEach,afterEach,expect,it,vi } from 'vitest'
import PayrollTaxPanel from '../components/PayrollTaxPanel'
import { RoleAccessProvider } from '../components/RoleAccess'
import { api,type CurrentUser } from '../api/client'
const who=(write=false):CurrentUser=>({user_id:7,username:'合成账号',employee_id:1,roles:['custom'],permissions:['payroll:read',...(write?['payroll:write']:[])],field_visibility:{'payroll:view_amount':{payroll:'visible'}}})
const policy={id:1,name:'已核对政策',effective_from:'2026-01-01',source:'合成政策依据',parameters:{monthly_threshold:'5000',brackets:[{lower:'0',upper:null,rate:'0.03',quick_deduction:'0'}]}}
const view=(write=false)=><ConfigProvider locale={zhCN}><App><RoleAccessProvider user={who(write)} permission="payroll:write" read="payroll:read" writeField={{code:"payroll:view_amount",context:"payroll"}}><PayrollTaxPanel/></RoleAccessProvider></App></ConfigProvider>
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/policies?')?{total:1,items:[policy]} as never:{total:0,items:[]} as never)
 vi.spyOn(api,'post').mockResolvedValue({} as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it('未打开个税资料时不读取额外资料',()=>{render(view());expect(api.get).not.toHaveBeenCalled()})
it('只读账号可查看个税资料，不显示维护或员工选择',async()=>{
 render(view());fireEvent.click(screen.getByRole('button',{name:'个税资料'}));await screen.findByText('已核对政策')
 expect(screen.queryByRole('button',{name:'另存个税参数'})).not.toBeInTheDocument()
 expect(screen.queryByRole('button',{name:'核对员工个税'})).not.toBeInTheDocument()
 expect(vi.mocked(api.get).mock.calls.some(([p])=>p.includes('staff-options'))).toBe(false)
 expect(api.post).not.toHaveBeenCalled()
})
it('维护账号打开个税参数表单，未核对完整资料不能提交',async()=>{
 render(view(true));fireEvent.click(screen.getByRole('button',{name:'个税资料'}));await screen.findByText('已核对政策')
 fireEvent.click(screen.getByRole('button',{name:'另存个税参数'}));await screen.findByLabelText('参数名称')
 fireEvent.click(screen.getByRole('button',{name:'保存新参数'}));await screen.findByText('请先核对政策',{}, {timeout:10000})
 expect(api.post).not.toHaveBeenCalled()
})
it('取消后重开不保留上次未保存的个税参数',async()=>{
 render(view(true));fireEvent.click(screen.getByRole('button',{name:'个税资料'}));await screen.findByText('已核对政策')
 fireEvent.click(screen.getByRole('button',{name:'另存个税参数'}));await screen.findByLabelText('参数名称')
 fireEvent.change(screen.getByLabelText('参数名称'),{target:{value:'未保存的参数'}})
 fireEvent.click(screen.getByRole('button',{name:/取\s*消/}))
 await waitFor(()=>expect(screen.queryByLabelText('参数名称')).not.toBeInTheDocument())
 fireEvent.click(screen.getByRole('button',{name:'另存个税参数'}));await screen.findByLabelText('参数名称')
 expect(screen.getByLabelText('参数名称')).toHaveValue('')
})
it('资料读取失败清空旧版本，并保留原位重试',async()=>{
 render(view());fireEvent.click(screen.getByRole('button',{name:'个税资料'}));await screen.findByText('已核对政策')
 vi.mocked(api.get).mockRejectedValue(Error('合成读取失败'));fireEvent.click(screen.getByRole('button',{name:'重读个税资料'}))
 await screen.findByText('合成读取失败');expect(screen.queryByText('已核对政策')).not.toBeInTheDocument()
 vi.mocked(api.get).mockImplementation(async path=>path.includes('/policies?')?{total:1,items:[policy]} as never:{total:0,items:[]} as never)
 fireEvent.click(screen.getByRole('button',{name:'重读个税资料'}));await screen.findByText('已核对政策')
})
it('权限撤去后旧个税表单关闭，恢复权限不自动重开',async()=>{
 const page=render(view(true));fireEvent.click(screen.getByRole('button',{name:'个税资料'}));await screen.findByText('已核对政策')
 fireEvent.click(screen.getByRole('button',{name:'另存个税参数'}));await screen.findByLabelText('参数名称')
 page.rerender(view(false));await waitFor(()=>expect(screen.queryByLabelText('参数名称')).not.toBeInTheDocument())
 page.rerender(view(true));expect(screen.queryByLabelText('参数名称')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
