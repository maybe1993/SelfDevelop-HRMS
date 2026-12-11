import { afterEach, expect, it, vi } from 'vitest'
import { api, onUnauthorized } from '../api/client'
import { downloadDocument, registerDocument } from '../api/payroll-source-documents'

const ID = '10000000-0000-4000-8000-000000000001'
afterEach(() => { document.cookie = 'csrf_token=; Max-Age=0; path=/'; vi.unstubAllGlobals() })

it('文件登记使用multipart原文件并沿用会话及安全校验，原JSON请求仍保持原格式', async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, status: 201, json: async () => ({ document_id: ID, idempotent: false,
    status: 'NEEDS_REVIEW', message: '原件已保管，仍待核对。', rows_available: false, original_available: false, payroll_integration: false }) } as unknown as Response)
  vi.stubGlobal('fetch', fetcher)
  document.cookie = 'csrf_token=normal-file-check; path=/'
  const file = new File(['原工资合成内容'], '原工资.csv', { type: 'text/csv' })
  const result = await registerDocument(file, ID)
  expect(result.document_id).toBe(ID)
  const [path, request] = fetcher.mock.calls[0] as [string, RequestInit]
  expect(path).toBe('/api/v1/payroll/source-documents')
  expect(request.method).toBe('POST'); expect(request.credentials).toBe('same-origin'); expect(request.cache).toBe('no-store')
  expect(request.headers).toEqual({ 'X-CSRF-Token': 'normal-file-check' })
  expect(request.body).toBeInstanceOf(FormData)
  expect((request.body as FormData).get('file')).toBeInstanceOf(File)
  await api.post('/v1/normal-json', { value: '正常表单' })
  const original = fetcher.mock.calls[1][1] as RequestInit
  expect(original.headers).toEqual({ 'X-CSRF-Token': 'normal-file-check', 'Content-Type': 'application/json' })
  expect(original.body).toBe(JSON.stringify({ value: '正常表单' })); expect(original.cache).toBeUndefined()
})

it('授权下载读取受控二进制响应，保留通用文件名且不缓存原件', async () => {
  const blob = new Blob(['原始文件字节'], { type: 'application/octet-stream' })
  const fetcher = vi.fn().mockResolvedValue({ ok: true, status: 200, blob: async () => blob,
    headers: { get: (name: string) => name === 'Content-Type' ? 'application/octet-stream' : 'attachment; filename="payroll-source.csv"' } } as unknown as Response)
  vi.stubGlobal('fetch', fetcher)
  const result = await downloadDocument(ID)
  expect(result).toEqual({ blob, filename: 'payroll-source.csv' })
  expect(fetcher).toHaveBeenCalledWith(`/api/v1/payroll/source-documents/${ID}/download`, expect.objectContaining({ method: 'GET', credentials: 'same-origin', cache: 'no-store' }))
})

it('登记结果没有读完整时提示重试本次登记并查找原结果', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 201, json: async () => { throw new SyntaxError('incomplete response') } } as unknown as Response))
  await expect(registerDocument(new File(['合成工资'], '原工资.csv'), ID)).rejects.toMatchObject({
    code: 'PAYROLL_DOCUMENT_RESPONSE_INCOMPLETE', status: 409,
    message: '暂时无法确认登记结果。请点击“重试本次登记”，系统会查找这次登记结果。',
  })
})

it('登录正常到期时沿用统一退出提示，不把错误响应当作原件下载', async () => {
  const expired = vi.fn(), unsubscribe = onUnauthorized(expired)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401 } as unknown as Response))
  try { await expect(downloadDocument(ID)).rejects.toMatchObject({ status: 401 }); expect(expired).toHaveBeenCalledOnce() }
  finally { unsubscribe() }
})
