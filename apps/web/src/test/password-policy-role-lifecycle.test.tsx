import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import RbacPage from '../pages/RbacPage'

const ruleUrl = '/v1/rbac/password-policy'
const manager: CurrentUser = {
  user_id: 21, username: 'synthetic-manager', employee_id: 31, roles: ['delegated'],
  is_super: false, permissions: ['system:rbac'],
}
const policy = { enabled: true, min_length: 14, min_types: 4, version: 1 }

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => (path === ruleUrl ? policy : []) as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function view(user: CurrentUser) {
  return <ConfigProvider locale={zhCN}><App><RbacPage user={user} /></App></ConfigProvider>
}

it.each([true, false])('已授予角色权限管理时可见规则，且撤回后立即隐藏，员工数据为全公司=%s', async unrestricted => {
  const user = { ...manager, data_scope_unrestricted: unrestricted }
  const put = vi.spyOn(api, 'put').mockResolvedValue(policy as never)
  const page = render(view(user))
  fireEvent.click(await screen.findByRole('tab', { name: '密码规则' }))
  const save = await screen.findByRole('button', { name: '保存密码规则' })
  expect(save).toBeEnabled()
  expect(screen.getByRole('button', { name: '重新读取规则' })).toBeVisible()
  expect(api.get).toHaveBeenCalledWith(ruleUrl)

  page.rerender(view({ ...user, permissions: ['employee:read'] }))
  expect(screen.queryByRole('tab', { name: '密码规则' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存密码规则' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '重新读取规则' })).not.toBeInTheDocument()
  fireEvent.click(save)
  expect(put).not.toHaveBeenCalled()
})

it('撤回后迟到的规则读回不会重新显示管理按钮或发起保存', async () => {
  let resolveRule!: (value: typeof policy) => void
  const delayed = new Promise<typeof policy>(resolve => { resolveRule = resolve })
  vi.mocked(api.get).mockImplementation(async path => (path === ruleUrl ? await delayed : []) as never)
  const put = vi.spyOn(api, 'put').mockResolvedValue(policy as never)
  const page = render(view({ ...manager, data_scope_unrestricted: true }))
  fireEvent.click(await screen.findByRole('tab', { name: '密码规则' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(ruleUrl))
  page.rerender(view({ ...manager, permissions: ['employee:read'], data_scope_unrestricted: true }))
  await act(async () => {
    resolveRule(policy)
    await delayed
  })
  expect(screen.queryByRole('tab', { name: '密码规则' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存密码规则' })).not.toBeInTheDocument()
  expect(put).not.toHaveBeenCalled()
})
