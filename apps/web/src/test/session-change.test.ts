import { afterEach, expect, it, vi } from 'vitest'
import { api, authApi, onPasswordChangeRequired, onUnauthorized, watchPageSession } from '../api/client'

function switchLogin(name: string) {
  document.cookie = 'csrf_token=' + name + '; path=/'
}
const clear: Array<() => void> = []
afterEach(() => {
  while (clear.length) clear.pop()?.()
  document.cookie = 'csrf_token=; Max-Age=0; path=/'
  vi.unstubAllGlobals()
})

it.each([401, 403, 200])('切换账号后不采用上一账号迟到的回复 %s', async status => {
  const expired = vi.fn()
  const reset = vi.fn()
  clear.push(onUnauthorized(expired), onPasswordChangeRequired(reset))
  switchLogin('first')
  const leave = watchPageSession()
  let finish!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn().mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ current: true }) }))
  const previous = api.get('/v1/attendance/monthly-report')
  leave()
  switchLogin('second')
  clear.push(watchPageSession())
  finish({ status, ok: status === 200, json: async () => ({ code: 'PASSWORD_CHANGE_REQUIRED', reason: '旧资料' }) } as Response)
  await expect(previous).rejects.toMatchObject({ code: 'LOGIN_CHANGED' })
  expect(expired).not.toHaveBeenCalled()
  expect(reset).not.toHaveBeenCalled()
  await expect(api.get('/v1/attendance/monthly-report')).resolves.toEqual({ current: true })
})

it.each(['json', 'blob'])('读取 %s 内容期间换号，文件及资料均不再交给原页面', async format => {
  switchLogin('first')
  const expired = vi.fn()
  clear.push(watchPageSession(), onUnauthorized(expired))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 200, ok: true, headers: new Headers(),
    [format]: async () => {
      switchLogin('second')
      return format === 'json' ? { amount: 25 } : new Blob(['合成原件'])
    },
  }))
  const result = format === 'json' ? api.get('/v1/payroll/details/1') : api.download('/v1/payroll/source-documents/1/download')
  await expect(result).rejects.toMatchObject({ code: 'LOGIN_CHANGED' })
  expect(expired).toHaveBeenCalledOnce()
})

it('另一标签已换号，旧页面不能用新账号提交，返回窗口时清理旧页面', async () => {
  switchLogin('first')
  const expired = vi.fn()
  clear.push(watchPageSession(), onUnauthorized(expired))
  const send = vi.fn()
  vi.stubGlobal('fetch', send)
  switchLogin('second')
  window.dispatchEvent(new Event('focus'))
  expect(expired).toHaveBeenCalledOnce()
  await expect(api.post('/v1/attendance/calculate', {})).rejects.toMatchObject({ code: 'LOGIN_CHANGED' })
  expect(send).not.toHaveBeenCalled()
})

it('同一账号收到登录失效提示仍退出，正常退出清除标记时仍可完成', async () => {
  switchLogin('first')
  const expired = vi.fn()
  clear.push(watchPageSession(), onUnauthorized(expired))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce({ status: 401, ok: false }).mockImplementationOnce(async () => {
    document.cookie = 'csrf_token=; Max-Age=0; path=/'
    return { status: 200, ok: true, json: async () => ({ message: '已退出登录' }) }
  }))
  await expect(api.get('/v1/attendance/monthly-report')).rejects.toMatchObject({ status: 401 })
  await expect(authApi.logout()).resolves.toEqual({ message: '已退出登录' })
  expect(expired).toHaveBeenCalledOnce()
})
