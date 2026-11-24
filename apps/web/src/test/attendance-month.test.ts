import { afterEach, describe, expect, it, vi } from 'vitest'
import { schedulingApi, type DailyAttendance } from '../api/scheduling'
import { loadAttendanceMonth } from '../api/attendanceMonth'
const rows = (start: number, count: number): DailyAttendance[] => Array.from({ length: count }, (_, n) => {
  const i = start + n - 1
  return { id: i + 1, employee_id: i % 20 + 1, work_date: `2026-11-${String(Math.floor(i / 20) + 1).padStart(2, '0')}` } as DailyAttendance
})
afterEach(() => vi.restoreAllMocks())
describe('完整月度日报读取', () => {
  it('读取600条和月末20人，依次取完三页', async () => {
    const get = vi.spyOn(schedulingApi, 'listDaily').mockImplementation(async p => ({ total: 600, items: rows(((p.page ?? 1) - 1) * 200 + 1, 200) }))
    const result = await loadAttendanceMonth('2026-11-01', '2026-11-30')
    expect(result).toHaveLength(600); expect(result.filter(r => r.work_date === '2026-11-30')).toHaveLength(20)
    expect(get.mock.calls.map(c => c[0].page)).toEqual([1, 2, 3])
  })
  it('空月只请求一次', async () => {
    const get = vi.spyOn(schedulingApi, 'listDaily').mockResolvedValue({ total: 0, items: [] })
    expect(await loadAttendanceMonth('2026-11-01', '2026-11-30')).toEqual([]); expect(get).toHaveBeenCalledTimes(1)
  })
  it('第二页失败不返回已读200条', async () => {
    vi.spyOn(schedulingApi, 'listDaily').mockResolvedValueOnce({ total: 201, items: rows(1, 200) }).mockRejectedValueOnce(new Error('offline'))
    await expect(loadAttendanceMonth('2026-11-01', '2026-11-30')).rejects.toThrow('offline')
  })
  it.each(['total', 'short', 'duplicate-id', 'duplicate-day', 'outside-month', 'bad-id', 'bad-total'])('拒绝不完整或不一致资料：%s', async kind => {
    const last = rows(201, 1)
    if (kind === 'duplicate-id') last[0].id = 1
    if (kind === 'duplicate-day') { last[0].employee_id = 1; last[0].work_date = '2026-11-01' }
    if (kind === 'outside-month') last[0].work_date = '2026-12-01'
    if (kind === 'bad-id') last[0].id = 0
    vi.spyOn(schedulingApi, 'listDaily').mockResolvedValueOnce({ total: kind === 'bad-total' ? 200.5 : 201, items: rows(1, 200) })
      .mockResolvedValueOnce({ total: kind === 'total' ? 202 : 201, items: kind === 'short' ? [] : last })
    await expect(loadAttendanceMonth('2026-11-01', '2026-11-30')).rejects.toThrow('重新读取')
  })
})
