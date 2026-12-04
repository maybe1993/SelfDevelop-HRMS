import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, authApi, type CurrentUser, type PasswordPolicy } from '../api/client'
import ChangePasswordPage from '../pages/ChangePasswordPage'
import RbacPage from '../pages/RbacPage'

const admin: CurrentUser = { user_id: 1, username: 'isolated-admin', employee_id: null,
  permissions: ['system:rbac'], roles: ['test-manager'] }
const defaults: PasswordPolicy = { enabled: false, min_length: 8, min_types: 2, version: 0 }
const updated: PasswordPolicy = { enabled: true, min_length: 14, min_types: 4, version: 1 }
const ruleText = '至少 14 位，数字、大写字母、小写字母、符号至少包含 4 类。'
let saved: PasswordPolicy

beforeEach(() => {
  saved = defaults
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/rbac/password-policy' || path === '/v1/auth/password-policy') return saved as never
    if (path.startsWith('/v1/rbac/employees?')) return { total: 0, items: [] } as never
    if (path.startsWith('/v1/rbac/users?')) return { total: 1, items: [{
      id: 8, username: 'isolated-staff', status: 'active', must_change_password: false,
      roles: [], configuration_token: 'c'.repeat(64),
    }] } as never
    return [] as never
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function openAdmin(who = admin) {
  return render(<ConfigProvider locale={zhCN}><App><RbacPage user={who} /></App></ConfigProvider>)
}

async function openSettings() {
  openAdmin()
  fireEvent.click(await screen.findByRole('tab', { name: '密码规则' }))
  return await screen.findByRole('button', { name: '保存密码规则' })
}

it('管理员编辑、保存和重新读取实际配置', async () => {
  const put = vi.spyOn(api, 'put').mockImplementation(async () => {
    saved = updated
    return saved as never
  })
  const submit = await openSettings()
  const toggle = screen.getByRole('switch', { name: '启用公司密码规则' })
  expect(toggle).not.toBeChecked()
  fireEvent.click(toggle)
  fireEvent.change(screen.getByRole('spinbutton', { name: '密码最少位数' }), { target: { value: '14' } })
  fireEvent.change(screen.getByRole('spinbutton', { name: '最少字符类别数' }), { target: { value: '4' } })
  fireEvent.click(submit)
  await waitFor(() => expect(put).toHaveBeenCalledWith('/v1/rbac/password-policy', {
    enabled: true, min_length: 14, min_types: 4, expected_version: 0,
  }))
  await screen.findByText('密码规则已保存')
  fireEvent.click(screen.getByRole('button', { name: '重新读取规则' }))
  expect(await screen.findByRole('switch', { name: '启用公司密码规则' })).toBeChecked()
  expect(screen.getByRole('spinbutton', { name: '密码最少位数' })).toHaveValue('14')
  expect(screen.getByRole('spinbutton', { name: '最少字符类别数' })).toHaveValue('4')
})

it('旧版本保存被拒后要求重新读取，重新读取显示生效值', async () => {
  const conflict = '另一位管理员已更新密码要求，请重新读取后再保存。'
  const put = vi.spyOn(api, 'put').mockImplementation(async () => {
    saved = updated
    throw new ApiError(409, { code: 'PASSWORD_RULE_CHANGED', message: conflict })
  })
  const submit = await openSettings()
  fireEvent.click(submit)
  await screen.findByText(conflict)
  expect(submit).toBeDisabled()
  fireEvent.click(submit)
  expect(put).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button', { name: '重新读取规则' }))
  await waitFor(() => {
    expect(screen.getByRole('switch', { name: '启用公司密码规则' })).toBeChecked()
    expect(screen.getByRole('spinbutton', { name: '密码最少位数' })).toHaveValue('14')
    expect(screen.getByRole('spinbutton', { name: '最少字符类别数' })).toHaveValue('4')
    expect(screen.getByRole('button', { name: '保存密码规则' })).toBeEnabled()
  })
})

it('未授予账号管理权限时不显示规则表单，也不读取管理设置', () => {
  openAdmin({ ...admin, permissions: [] })
  expect(screen.queryByRole('tab', { name: '密码规则' })).not.toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalledWith('/v1/rbac/password-policy')
})

it('新建、重置及批量账号表单读取并提示同一生效要求', async () => {
  saved = updated
  openAdmin()
  fireEvent.click(await screen.findByRole('tab', { name: '用户账号' }))
  const accountActions = [/新\s*建\s*账\s*号/, /编\s*辑/, /为无账号员工批量生成账号/]
  for (const name of accountActions) {
    fireEvent.click(await screen.findByRole('button', { name }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(text => text.startsWith(ruleText))).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: /取\s*消/ }))
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
  }
})

it('首次改密展示最新要求，并显示后台拒绝而保持在改密页', async () => {
  saved = updated
  const responseMessage = '请满足公司规定的密码要求。'
  const change = vi.spyOn(authApi, 'changePassword').mockRejectedValue(
    new ApiError(422, { code: 'PASSWORD_COMPANY_RULE', message: responseMessage }),
  )
  const done = vi.fn()
  render(<MemoryRouter><App><ChangePasswordPage required onSuccess={done} /></App></MemoryRouter>)
  expect(await screen.findByText(ruleText)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('原密码'), { target: { value: 'isolated-old-only' } })
  fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'isolated-new-only' } })
  fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'isolated-new-only' } })
  fireEvent.click(screen.getByTestId('submit-password'))
  expect(await screen.findByText(responseMessage)).toBeInTheDocument()
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  expect(change).toHaveBeenCalledTimes(1)
  expect(done).not.toHaveBeenCalled()
})
