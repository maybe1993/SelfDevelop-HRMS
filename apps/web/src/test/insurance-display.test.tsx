import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import InsurancePage from '../pages/InsurancePage'

const user: CurrentUser = { user_id: 21, username: '合成参保经办', employee_id: 11,
  permissions: ['insurance:read', 'insurance:write'], roles: ['configured'], field_visibility: {} }
const page = (who: CurrentUser) => <App><InsurancePage user={who} /></App>
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('staff-options')) return {total: 0, items: []} as never
    if (path.includes('policies')) return [] as never
    return [{id: 1, employee_id: 11, employee_name: '合成参保员工', employee_no: 'S11',
      policy_name: '合成政策', effective_from: '2026-01-01', effective_to: null, declared_base: '***', status: 'active'}] as never
  })
  vi.spyOn(api, 'post').mockResolvedValue([{employee_id: 11, employee_name: '合成参保员工', employee_no: 'S11',
    ok: true, policy_name: '合成政策', base_used: '***', si_employee: '***', hf_employee: '***',
    employer_total: '***', amounts_hidden: true}] as never)
})
afterEach(() => {cleanup();vi.restoreAllMocks()})

it('可看参保情况但不能看金额时显示隐藏说明，合计不显示错误数值', async () => {
  render(page(user))
  await screen.findByText('合成参保员工', {}, {timeout: 90000})
  expect(screen.getByText('合计金额：***（当前账号不能查看）')).toBeInTheDocument()
  expect(screen.queryByText(/NaN/)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name: /员工参保/})).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('员工参保', {selector: '.ant-segmented-item-label'}))
  await screen.findByText('合成参保员工', {}, {timeout: 90000})
  expect(screen.getByText('***')).toBeInTheDocument()
  expect(vi.mocked(api.post).mock.calls.every(([path]) => path.startsWith('/v1/insurance/preview?period='))).toBe(true)
})

it('仅收回金额显示许可也关闭参保表单，不更改原有功能权限', async () => {
  const visible = {...user, field_visibility: {'insurance:view_base': {insurance: 'visible' as const}}}
  const view = render(page(visible))
  const create = await screen.findByRole('button', {name: /员工参保/}, {timeout: 90000})
  fireEvent.click(create);await screen.findByRole('dialog', {}, {timeout: 90000})
  view.rerender(page(user))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), {timeout: 90000})
  expect(screen.queryByRole('button', {name: /员工参保/})).not.toBeInTheDocument()
  view.rerender(page(visible))
  await screen.findByRole('button', {name: /员工参保/}, {timeout: 90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

it.each([null,'6000.00'])('五险与公积金分开列出申报基数，保留可核对的共同计算基数 %s',async used=>{
  vi.mocked(api.post).mockResolvedValue([{employee_id:11,employee_name:'合成参保员工',employee_no:'S11',ok:true,
    si_base:'6500.00',hf_base:'7800.00',base_used:used,si_employee:'321.00',hf_employee:'90.00',employer_total:'88.00'}] as never)
  render(page({...user,field_visibility:{'insurance:view_base':{insurance:'visible'}}}))
  expect(await screen.findByText('五险申报基数：6500.00', {}, {timeout:90000})).toBeVisible()
  expect(screen.getByText('公积金申报基数：7800.00')).toBeVisible()
  if (used) expect(screen.getByText('计算采用的基数：6000.00')).toBeVisible()
  else expect(screen.queryByText(/计算采用的基数：|¥ null/)).not.toBeInTheDocument()
})
