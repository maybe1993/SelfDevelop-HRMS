import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { RoleAccessProvider } from '../components/RoleAccess'
import { ContractReminders } from '../components/ContractReminders'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
function show(permissions: string[], isSuper = false) {
  return render(<RoleAccessProvider user={{ is_super: isSuper, user_id: 1, username: 'hr', employee_id: null, roles: [], permissions: ['employee:read', ...permissions] }}
    read="employee:read" permission="employee:write"><ContractReminders /></RoleAccessProvider>)
}
it('只有合同查看权时不显示提醒设置或收件入口', () => {
  show([])
  expect(screen.queryByRole('button', { name: /到期提醒/ })).not.toBeInTheDocument()
})
it('负责设置的人可启用提醒并保存提前天数', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ enabled: false, advance_days: 30 })
  const put = vi.spyOn(api, 'put').mockResolvedValue({})
  show(['employee:contract_alert_manage'])
  expect(screen.queryByRole('button', { name: '我的合同到期提醒' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '设置到期提醒' }))
  const checkbox = await screen.findByRole('checkbox', { name: '启用合同到期提醒' }, { timeout: 20000 })
  fireEvent.click(checkbox)
  fireEvent.change(screen.getByRole('spinbutton', { name: '提前天数' }), { target: { value: '15' } })
  fireEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(put).toHaveBeenCalledWith('/v1/hr/contract-reminders/settings', { enabled: true, advance_days: 15 }), { timeout: 20000 })
})
it('负责收件的人能核对员工合同和到期日并标记已读', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ total: 1, items: [{ contract_id: 19, contract_no: 'TEST-19', employee_name: '测试员工',
    sent_on: '2026-12-01', end_date: '2026-12-11', read: false }] })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ read: true })
  show(['employee:contract_alert_receive'])
  expect(screen.queryByRole('button', { name: '设置到期提醒' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '我的合同到期提醒' }))
  await waitFor(() => expect(screen.getByText('2026-12-11')).toBeVisible(), { timeout: 20000 })
  expect(screen.getByText('测试员工')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '标记已读' }))
  await waitFor(() => expect(screen.getByText('已读')).toBeVisible(), { timeout: 20000 })
  expect(post).toHaveBeenCalledWith('/v1/hr/contract-reminders/19/read')
})

it('系统管理员能设置提醒，只有明确担任收件人时才有自己的提醒入口', () => {
  const first = show([], true)
  expect(screen.getByRole('button', { name: '设置到期提醒' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '我的合同到期提醒' })).not.toBeInTheDocument()
  first.unmount()
  show(['employee:contract_alert_receive'], true)
  expect(screen.getByRole('button', { name: '我的合同到期提醒' })).toBeVisible()
})
