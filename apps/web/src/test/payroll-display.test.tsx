import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const permissions = ['payroll:read','payroll:write','payroll:calculate','payroll:lock','payroll:adjust','payroll:issue_payslip']
const user: CurrentUser = { user_id: 7, username: '合成工资角色', employee_id: 1, roles: ['configured'], permissions, field_visibility: {} }
const visible = {...user, field_visibility: {'payroll:view_amount': {payroll: 'visible' as const}}}
const page = (who: CurrentUser) => <App><PayrollPage user={who} /></App>
let amountsHidden: boolean
beforeEach(() => {
  amountsHidden = true
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{id:1,code:'DISPLAY',name:'显示权限核对',version:'v1',status:'published',effective_from:'2026-01-01'}] as never
    if (path === '/v1/payroll/schemes/1/items') return [{id:2,code:'BASE',name:'基本工资',formula:amountsHidden?'***':'9600',item_type:'income',calc_order:1,taxable:true}] as never
    if (path === '/v1/payroll/tasks') return [{id:3,whole_task_visible:true,period:'2026-11',status:'locked',employee_count:1,total_net:amountsHidden?'***':'9600',total_tax:amountsHidden?'***':'0'}] as never
    if (path.includes('staff-options') || path.includes('/payroll/tax/')) return {total:0,items:[]} as never
    return [] as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({message:'合成保存成功'} as never)
})
afterEach(() => {cleanup();vi.restoreAllMocks()})

it('金额不可见时保留工资页面和状态，关闭全部金额维护入口及选人', async () => {
  render(page(user));await screen.findByText('方案：显示权限核对', {}, {timeout:90000})
  expect(screen.getAllByText('¥ ***')).toHaveLength(2)
  expect(screen.queryAllByRole('button', {name:/新建方案|新增薪资项|取消发布|试算|锁定|发放工资条/})).toHaveLength(0)
  expect(screen.queryByRole('combobox', {name:'选择试算员工'})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('staff-options'))).toBe(false)
  fireEvent.click(screen.getByRole('button', {name:'个税资料'}))
  await screen.findByText(/当前账号不能查看员工个税金额和填写说明/, {}, {timeout:90000})
  expect(screen.queryByRole('button', {name:'另存个税参数'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'核对员工个税'})).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('只收回金额显示许可时销毁旧工资发放确认，恢复后不自动重开', async () => {
  amountsHidden = false
  const view = render(page(visible))
  fireEvent.click(await screen.findByRole('button', {name:'发放工资条'}, {timeout:90000}))
  await screen.findByRole('dialog', {}, {timeout:90000})
  amountsHidden = true;view.rerender(page(user))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), {timeout:90000})
  await screen.findByText('方案：显示权限核对', {}, {timeout:90000})
  expect(screen.queryByRole('button', {name:'发放工资条'})).not.toBeInTheDocument()
  amountsHidden = false;view.rerender(page(visible))
  await screen.findByRole('button', {name:'发放工资条'}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
