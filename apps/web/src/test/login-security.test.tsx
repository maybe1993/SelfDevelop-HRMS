import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { App as AntApp } from 'antd'
import App from '../App'
import { authApi } from '../api/client'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
function open(path: string, required: boolean) {
  vi.spyOn(authApi, 'me').mockResolvedValue({ user_id: 1, username: 'isolated', employee_id: null,
    permissions: [], roles: [], must_change_password: required })
  return render(<MemoryRouter initialEntries={[path]}><AntApp><App /></AntApp></MemoryRouter>)
}

describe('必须改密的页面约束', () => {
  it('直接打开业务地址也会回到改密页', async () => {
    open('/payroll', true)
    expect(await screen.findByRole('heading', { name: '修改密码' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '退出登录' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '返回工作台' })).not.toBeInTheDocument()
  })
  it('刷新改密页后仍保留约束', async () => {
    open('/change-password', true)
    expect(await screen.findByRole('button', { name: '退出登录' })).toBeInTheDocument()
  })
  it('主动改密成功后清除旧登录并显示登录页', async () => {
    vi.spyOn(authApi, 'changePassword').mockResolvedValue({ message: '密码修改成功，请重新登录' })
    open('/change-password', false)
    await screen.findByRole('button', { name: '返回工作台' })
    fireEvent.change(screen.getByLabelText('原密码'), { target: { value: 'isolated-old-only' } })
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'isolated-new-only' } })
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'isolated-new-only' } })
    fireEvent.click(screen.getByTestId('submit-password'))
    await waitFor(() => expect(authApi.changePassword).toHaveBeenCalledWith('isolated-old-only', 'isolated-new-only'))
    expect(await screen.findByText('请使用公司账号登录')).toBeInTheDocument()
  })
})
