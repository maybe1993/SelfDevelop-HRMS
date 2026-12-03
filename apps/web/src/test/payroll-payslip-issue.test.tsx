import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const user=(permissions:string[]):CurrentUser=>({user_id:7,username:'合成自定义薪资账号',employee_id:3,roles:['custom'],permissions,field_visibility:{'payroll:view_amount':{payroll:'visible'}}})
const read=['payroll:read'], issue=[...read,'payroll:issue_payslip']
let status:string
let lockEvidence: { whole_task_visible?: boolean; locked_by_login?: string | null; locked_at?: string }
beforeEach(()=>{
 status='locked'
 lockEvidence = {whole_task_visible:true}
 vi.spyOn(api,'get').mockImplementation(async path=>{
  if(path==='/v1/payroll/schemes')return [{id:1,code:'ISSUE',name:'工资条发放核对',version:'v1',status:'published',effective_from:'2026-01-01'}] as never
  if(path==='/v1/payroll/tasks')return [{...lockEvidence,id:22,period:'2026-10',status,employee_count:2,total_net:'19200.0000',total_tax:'0.0000'}] as never
  return [] as never
 })
 vi.spyOn(api,'post').mockResolvedValue({issued:2,skipped:0,message:'本期工资条：新发放 2 人，此前已发 0 人。'} as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
const page=(permissions=issue)=>render(<ConfigProvider locale={zhCN}><App><PayrollPage user={user(permissions)} /></App></ConfigProvider>)
it('有独立发放权限时按所选记录的月份人数确认，取消不提交',async()=>{
 page();fireEvent.click(await screen.findByRole('button',{name:'发放工资条'}))
 const dialog=await screen.findByRole('dialog')
 expect(dialog).toHaveAccessibleName('发放 2026-10 的工资条？')
 expect(within(dialog).getByText(/2人/)).toBeInTheDocument()
 expect(within(dialog).getByText(/19200/)).toBeInTheDocument()
 fireEvent.click(within(dialog).getByRole('button',{name:/取\s*消/}))
 expect(api.post).not.toHaveBeenCalled()
})
it('明确确认后仅提交所选工资记录，并显示实际发放结果',async()=>{
 page();fireEvent.click(await screen.findByRole('button',{name:'发放工资条'}))
 fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'确认发放'}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledExactlyOnceWith('/v1/payroll/tasks/22/issue-payslips'))
 expect(await screen.findByText(/新发放 2 人/)).toBeInTheDocument()
})
it.each([{permissions:read},{permissions:[...read,'payroll:write']},{permissions:[...read,'payroll:lock']}])('查看、维护或锁定权限不能替代发放权限：$permissions',async({permissions})=>{
 page(permissions);await screen.findByText('方案：工资条发放核对')
 expect(screen.queryByRole('button',{name:'发放工资条'})).not.toBeInTheDocument()
})
it('尚未锁定的记录不开放发放',async()=>{
 status='calculated';page();await screen.findByText('方案：工资条发放核对')
 expect(screen.queryByRole('button',{name:'发放工资条'})).not.toBeInTheDocument()
})
it('收回权限后关闭旧确认框，不提交原操作',async()=>{
 const view=page();fireEvent.click(await screen.findByRole('button',{name:'发放工资条'}));await screen.findByRole('dialog')
 view.rerender(<ConfigProvider locale={zhCN}><App><PayrollPage user={user(read)} /></App></ConfigProvider>)
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 expect(api.post).not.toHaveBeenCalled()
})
it('发放失败保留工资记录，明确再次发放后显示此前已发人数',async()=>{
 vi.mocked(api.post).mockRejectedValueOnce(new Error('发放未完成，请稍后重试')).mockResolvedValue({issued:0,skipped:2,message:'本期工资条：新发放 0 人，此前已发 2 人。'} as never)
 page();fireEvent.click(await screen.findByRole('button',{name:'发放工资条'}));fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'确认发放'}))
 expect(await screen.findByText('发放未完成，请稍后重试')).toBeInTheDocument()
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 fireEvent.click(screen.getByRole('button',{name:'发放工资条'}));fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:'确认发放'}))
 expect(await screen.findByText(/此前已发 2 人/)).toBeInTheDocument()
 expect(api.post).toHaveBeenCalledTimes(2)
})
it('锁定确认也使用该条记录的月份，不使用当前试算月份',async()=>{
 status='calculated';page([...read,'payroll:lock']);fireEvent.click(await screen.findByRole('button',{name:/^锁\s*定$/}))
 expect(await screen.findByRole('dialog')).toHaveAccessibleName('锁定 2026-10 的工资？')
})

it('整批工资可见时显示锁定账号，旧记录明确标记，部分可见时隐藏', async () => {
 lockEvidence = {whole_task_visible:true, locked_by_login:'薪资演示账号', locked_at:'2026-11-10T12:00:00Z'}
 const first = page(read)
 await screen.findByText('锁定账号：薪资演示账号')
 expect(screen.getByText(/锁定时间/)).toBeInTheDocument()
 first.unmount()
 lockEvidence = {whole_task_visible:true, locked_by_login:null}
 const second = page(read)
 await screen.findByText('历史记录未登记锁定账号')
 second.unmount()
 lockEvidence = {whole_task_visible:false, locked_by_login:null}
 const partial = page(issue)
 await screen.findAllByText('已锁定')
 expect(screen.queryByText('历史记录未登记锁定账号')).not.toBeInTheDocument()
 expect(screen.queryByRole('button',{name:'银行代发'})).not.toBeInTheDocument()
 expect(screen.queryByRole('button',{name:'发放工资条'})).not.toBeInTheDocument()
 partial.unmount()
 status='calculated'
 page([...read,'payroll:lock'])
 await screen.findByText('2026-10')
 expect(screen.queryByRole('button',{name:/^锁\s*定$/})).not.toBeInTheDocument()
})
