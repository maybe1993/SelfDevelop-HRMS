import { afterEach, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/client'
import { errorText, fieldText, permissionText } from '../utils/user-text'

afterEach(() => vi.unstubAllGlobals())

it('权限和导入字段显示中文，内部编号保持原样', () => {
  expect(permissionText('attendance:leave_proof_read')).toBe('请假证明原件的查看权限')
  expect(fieldText('proof_id')).toBe('请假证明')
  expect(fieldText('end_minute')).toBe('结束时间')
  expect(permissionText('attendance:import')).toBe('考勤管理的导入权限')
  expect(permissionText('portal:access')).toBe('员工中心权限')
  expect(permissionText('payroll:piecework_read')).toBe('计件资料的查看权限')
  expect(permissionText('payroll:piecework_write')).toBe('计件资料的录入权限')
  expect(permissionText('payroll:piecework_review')).toBe('计件资料的审核权限')
  expect(permissionText('future:unknown')).toBe('这项功能')
  expect(fieldText('punch_minute')).toBe('打卡时间')
  expect(fieldText('unexpected_field')).toBe('相关填写项')
})

it('中文业务原因保留，英文运行错误改为操作提示', () => {
  expect(errorText(409, '期间已锁定，请先联系HR核对')).toBe('期间已锁定，请先联系HR核对')
  expect(errorText(422, 'Input should be a valid date')).toContain('必填项、日期和数值')
  expect(errorText(500, 'asyncpg 错误 SELECT employee')).not.toContain('SELECT')
})

it('错误提示通俗化时仍保留原错误码、HTTP状态、字段键和原始消息', () => {
  const e = new ApiError(422, { code: 'VALIDATION_ERROR', message: 'Input should be a valid date', errors: [{ field: 'start_date', message: 'Input should be a valid date' }] })
  expect(e.status).toBe(422)
  expect(e.code).toBe('VALIDATION_ERROR')
  expect(e.rawMessage).toBe('Input should be a valid date')
  expect(e.fieldErrors.start_date).toContain('填写内容有误')
  expect(e.message).not.toContain('Input')
})

it('断网时给中文重试说明，不把浏览器英文错误显示给员工', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
  await expect(api.get('/v1/example')).rejects.toMatchObject({ status: 0, code: 'NETWORK_UNAVAILABLE', message: '暂时无法连接系统，请检查网络后重试。' })
})

it('返回英文校验结果时使用中文说明，成功业务资料不被改写', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce({ status: 422, ok: false, json: async () => ({ detail: [{ loc: ['body', 'start_date'], msg: 'Field required' }] }) })
    .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ name: '快照公司', code: 'RAW_CODE', message: '自定义原内容' }) })
  vi.stubGlobal('fetch', fetcher)
  await expect(api.post('/v1/example', {})).rejects.toMatchObject({ status: 422, message: '填写内容有误，请检查必填项、日期和数值后重试。' })
  expect(await api.get('/v1/example')).toEqual({ name: '快照公司', code: 'RAW_CODE', message: '自定义原内容' })
})

it('提交后连接中断或回执不完整时，提示先查记录再决定是否重试', async () => {
  const fetcher = vi.fn().mockRejectedValueOnce(new TypeError('Load failed'))
    .mockResolvedValueOnce(new Response('<html>', { status: 201 }))
  vi.stubGlobal('fetch', fetcher)
  for (const code of ['NETWORK_UNAVAILABLE', 'INCOMPLETE_RESPONSE']) {
    await expect(api.post('/v1/example', {})).rejects.toMatchObject({
      code, message: expect.stringContaining('请先刷新并查看记录'),
    })
  }
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('页面收到截断的资料或空错误回执时显示可读提示', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('{', { status: 200 }))
    .mockResolvedValueOnce(new Response('null', { status: 429 })))
  await expect(api.get('/v1/example')).rejects.toMatchObject({
    status: 200, code: 'INCOMPLETE_RESPONSE', message: '没有收到完整内容，请刷新后再试。',
  })
  await expect(api.get('/v1/example')).rejects.toMatchObject({ status: 429, code: 'UNKNOWN' })
})
