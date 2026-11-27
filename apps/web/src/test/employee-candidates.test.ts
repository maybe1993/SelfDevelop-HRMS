import { candidateApi } from '../api/employeeCandidates'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { type RosterItem } from '../api/hr'
import { loadEmployeeCandidates } from '../api/employeeCandidates'

const rows = (start: number, count: number): RosterItem[] =>
  Array.from({ length: count }, (_, i) => ({ id: start + i, name: '演示员工', employee_no: `E${start + i}` } as RosterItem))

afterEach(() => vi.restoreAllMocks())

describe('考勤员工候选名单分页', () => {
  it('201人全部可选，依次读取两页，不超过接口每页200人限制', async () => {
    const roster = vi.spyOn(candidateApi, 'list')
      .mockResolvedValueOnce({ total: 201, items: rows(1, 200) })
      .mockResolvedValueOnce({ total: 201, items: rows(201, 1) })
    const result = await loadEmployeeCandidates()
    expect(result).toHaveLength(201)
    expect(result[200]).toEqual({ id: 201, name: '演示员工（E201）' })
    expect(roster.mock.calls).toEqual([[{ page: 1, page_size: 200 }], [{ page: 2, page_size: 200 }]])
  })

  it('空名单正常结束，不多请求一页', async () => {
    const roster = vi.spyOn(candidateApi, 'list').mockResolvedValue({ total: 0, items: [] })
    expect(await loadEmployeeCandidates()).toEqual([])
    expect(roster).toHaveBeenCalledTimes(1)
  })

  it('后续页失败时拒绝整份名单，不返回前200人', async () => {
    vi.spyOn(candidateApi, 'list').mockResolvedValueOnce({ total: 201, items: rows(1, 200) })
      .mockRejectedValueOnce(new Error('network unavailable'))
    await expect(loadEmployeeCandidates()).rejects.toThrow()
  })

  it.each(['total-change', 'duplicate', 'short-page', 'bad-total'])(
    '名单不完整或读取期间变化时提示重新加载：%s', async kind => {
      vi.spyOn(candidateApi, 'list').mockResolvedValueOnce({ total: kind === 'bad-total' ? -1 : 201, items: rows(1, 200) })
        .mockResolvedValueOnce({ total: kind === 'total-change' ? 202 : 201,
          items: kind === 'short-page' ? [] : rows(kind === 'duplicate' ? 200 : 201, 1) })
      await expect(loadEmployeeCandidates()).rejects.toThrow('重新加载')
    },
  )
})
