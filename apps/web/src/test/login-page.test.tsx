import { App } from 'antd'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, authApi } from '../api/client'
import LoginPage from '../pages/LoginPage'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('保留账号锁定的实际原因和等待时间，并指引联系系统管理员', async () => {
  const message = '登录失败次数过多，账号已临时锁定，请 3 分钟后再试'
  vi.spyOn(authApi, 'login').mockRejectedValueOnce(new ApiError(423, { code: 'ACCOUNT_LOCKED', message }))
  const onSuccess = vi.fn()
  render(<MemoryRouter><App><LoginPage onSuccess={onSuccess} /></App></MemoryRouter>)

  fireEvent.change(screen.getByTestId('login-username'), { target: { value: '合成账号' } })
  fireEvent.change(screen.getByTestId('login-password'), { target: { value: 'isolated-invalid-password' } })
  fireEvent.click(screen.getByTestId('login-submit'))

  expect(await screen.findByText(message)).toBeVisible()
  expect(screen.getByText('请按提示等待后再登录。如果仍无法登录，请联系系统管理员协助。')).toBeVisible()
  expect(screen.queryByText(/暴力破解/)).not.toBeInTheDocument()
  expect(onSuccess).not.toHaveBeenCalled()
})
