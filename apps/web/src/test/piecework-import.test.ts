import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { loadPieceworkLatest, type PieceworkVersion } from '../api/piecework'
import { pieceworkImport, PIECEWORK_HEADERS } from '../utils/piecework-import'

afterEach(() => vi.restoreAllMocks())
const people = [{ id: 11, employee_no: 'PW11', name: '合成员工' }]
const csv = (row = 'PW11,合成项目,250.125,件,2.3456,本月产量记录') => '\ufeff'+PIECEWORK_HEADERS.join(',')+'\r\n'+row
it('数量及单价保留字符串，零数量明确保留并携带原提交编号', () => {
  const result = pieceworkImport(csv('PW11,合成项目,0,件,2.3456,明确零产量'), people, [{ employee_id: 11, id: 21 } as PieceworkVersion])
  expect(result).toEqual([{ employee_id: 11, expected_version_id: 21, lines: [{ project: '合成项目', quantity: '0', unit: '件', unit_price: '2.3456', source: '明确零产量' }] }])
})
it.each([
  ['其他工号,合成项目,1,件,2,产量记录', /工号不在可管理/],
  ['PW11,合成项目,-1,件,2,产量记录', /数量和单价/],
  ['PW11,合成项目,0.00001,件,2,产量记录', /最多4位小数/],
  ['PW11,合成项目,1,件,2,', /来源说明/],
  ['PW11,合成项目,1,件,2', /列数不完整/],
])('异常行整批拒绝：%s', (row, error) => expect(() => pieceworkImport(csv(row), people, [])).toThrow(error))
it('同一员工多项目合并成一份提交，不把每行重复建成一个员工', () => {
  const result = pieceworkImport(csv('PW11,项目甲,2,件,3,记录甲\nPW11,项目乙,4,件,5,记录乙'), people, [])
  expect(result).toHaveLength(1); expect(result[0]!.lines).toHaveLength(2)
})
it('导入前完整分页读取，不能把第一页当成所有原提交', async () => {
  const rows = Array.from({ length: 101 }, (_, n) => ({ sheet_id: n+1, id: n+301, employee_id: n+1 }))
  vi.spyOn(api, 'get').mockImplementation(async path => ({ total: 101, items: path.includes('page=2&') ? rows.slice(100) : rows.slice(0, 100) }) as never)
  expect(await loadPieceworkLatest('2026-11')).toHaveLength(101)
  expect(api.get).toHaveBeenCalledTimes(2)
})
it.each(['total-change', 'duplicate', 'missing'] as const)('分页资料%s时拒绝继续导入', async mode => {
  vi.spyOn(api, 'get').mockImplementation(async path => (path.includes('page=1&')
    ? { total: 2, items: [{ sheet_id: 1, id: 1 }] }
    : { total: mode === 'total-change' ? 3 : 2, items: mode === 'missing' ? [] : [{ sheet_id: 1, id: 2 }] }) as never)
  await expect(loadPieceworkLatest('2026-11')).rejects.toThrow(/资料|完整/)
})
