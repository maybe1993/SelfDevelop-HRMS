import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const user=(permissions:string[]):CurrentUser=>({user_id:7,username:'合成自定义薪资账号',employee_id:3,roles:['custom'],permissions,field_visibility:{'payroll:view_amount':{payroll:'visible'}}})
const read=['payroll:read'], issue=[...read,'payroll:issue_payslip']
let status:string
let lockEvidence: { whole_task_visible?: boolean; locked_by_login?: string | null; locked_at?: string; reopen_followup?: boolean }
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
it('同一工资月的补算记录有单独的批次说明', async () => {
 lockEvidence.reopen_followup = true
 page(read)
 expect(await screen.findByText('补算批次')).toBeInTheDocument()
})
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

it('无法确认锁定结果时提示先刷新，已锁定的任务不会再次提交', async () => {
  status = 'calculated'
  vi.mocked(api.post).mockImplementationOnce(async () => {
    status = 'locked'
    throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '暂时无法确认操作结果。' })
  })
  page([...read, 'payroll:lock'])
  fireEvent.click(await screen.findByRole('button', { name: /^锁\s*定$/ }))
  const prompt = within(await screen.findByRole('dialog'))
  expect(prompt.getByText(/下月工资尚未开始试算时.*按人重开.*付款需另行核对/)).toBeInTheDocument()
  fireEvent.click(prompt.getByRole('button', { name: '确认锁定' }))

  expect(await screen.findByText('暂时无法确认工资是否锁定。请刷新算薪记录，确认仍未锁定后再试。')).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/v1/payroll/tasks/22/lock')
  fireEvent.click(screen.getByRole('button', { name: '刷新算薪记录' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: /^锁\s*定$/ })).not.toBeInTheDocument())
  expect(await screen.findAllByText('已锁定')).not.toHaveLength(0)
  expect(api.post).toHaveBeenCalledTimes(1)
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

it('同一薪资专员只能从已锁定且全批可见的工资打开银行代发', async () => {
  const exporter = user([...read, 'payroll:bank_export'])
  exporter.field_visibility = { ...exporter.field_visibility, 'employee:view_bank': {payroll:'visible'} }
  const tasks = [
    {id:31, period:'2026-09', status:'locked', whole_task_visible:false},
    {id:32, period:'2026-10', status:'locked', whole_task_visible:true},
    {id:33, period:'2026-11', status:'calculated', whole_task_visible:true},
  ].map(task => ({...task, employee_count:2, total_net:'800.00', total_tax:'0.00'}))
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{id:1, code:'BANK', name:'代发核对', version:'v1', status:'published', effective_from:'2026-01-01'}] as never
    if (path === '/v1/payroll/tasks') return tasks as never
    if (path.includes('/bank-exports')) return {items:[], next_before:null} as never
    return [] as never
  })
  render(<ConfigProvider locale={zhCN}><App><PayrollPage user={exporter} /></App></ConfigProvider>)
  const rowFor = (period: string) => screen.getByText(period).closest('tr')!
  const open = await screen.findByRole('button', {name:'银行代发'})
  expect(within(rowFor('2026-09')).queryByRole('button', {name:'银行代发'})).toBeNull()
  expect(within(rowFor('2026-11')).queryByRole('button', {name:'银行代发'})).toBeNull()
  expect(within(rowFor('2026-10')).getByRole('button', {name:'银行代发'})).toBe(open)
  fireEvent.click(open)
  expect(await screen.findByRole('dialog')).toHaveAccessibleName('2026-10 银行代发')
  const requests = vi.mocked(api.get).mock.calls.map(([path]) => path).filter(path => path.includes('/bank-exports'))
  expect(requests).toHaveLength(1)
  expect(requests[0].split('?')[0]).toBe('/v1/payroll/tasks/32/bank-exports')
})

it('病假工资依据尚未核对时指向原明细和重新试算，任务保持可核对', async () => {
  status = 'calculated'
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, {
    code: 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', message: '病假工资尚待核对。',
  }))
  page([...read, 'payroll:lock'])
  fireEvent.click(await screen.findByRole('button', { name: /^锁\s*定$/ }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '确认锁定' }))
  expect(await screen.findByText(/用原方案、月份和人员重新试算后再锁定/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '核对工资明细' })).toBeInTheDocument()
  expect(screen.queryByText('已锁定')).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/v1/payroll/tasks/22/lock')
})
