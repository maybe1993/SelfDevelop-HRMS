import { expect, it, vi } from 'vitest'
import { authApi, onUnauthorized } from '../api/client'

it('登录时输入有误，显示账号或密码提示并保留当前表单', async () => {
  const expired = vi.fn()
  const unsubscribe = onUnauthorized(expired)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    status: 401, ok: false, json: async () => ({ code: 'LOGIN_FAILED', message: '用户名或密码错误' }),
  }))
  try {
    await expect(authApi.login('test', 'example')).rejects.toMatchObject({
      code: 'LOGIN_FAILED', message: '用户名或密码错误',
    })
    expect(expired).not.toHaveBeenCalled()
  } finally {
    unsubscribe()
    vi.unstubAllGlobals()
  }
})
