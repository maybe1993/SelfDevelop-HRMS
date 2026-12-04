import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { loadPieceworkLatest, type PieceworkVersion } from '../api/piecework'
import { pieceworkImport, quotePieceworkImport, importedLinePayload, PIECEWORK_HEADERS } from '../utils/piecework-import'

afterEach(() => vi.restoreAllMocks())
const people = [{ id: 11, employee_no: 'PW11', name: '合成员工' }]
const OLD_HEADERS = ['工号', '计件项目', '数量', '单位', '单价', '来源说明']
const csv = (row = 'PW11,合成项目,250.125,件,2.3456,本月产量记录') => '\ufeff'+OLD_HEADERS.join(',')+'\r\n'+row
it('数量及单价保留字符串，零数量明确保留并携带原提交编号', () => {
  const result = pieceworkImport(csv('PW11,合成项目,0,件,2.3456,明确零产量'), people, [{ employee_id: 11, id: 21 } as PieceworkVersion])
  expect(result).toEqual([{ employee_id: 11, expected_version_id: 21, lines: [{ project: '合成项目', quantity: '0', unit: '件', unit_price: '2.3456', source: '明确零产量', csvRow: 2, department: '' }] }])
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

it('新模板跨月按实际生产月份和借调部门报价，保留原工资期', async () => {
  const imported = pieceworkImport(PIECEWORK_HEADERS.join(',')+'\nPW11,项目甲,4,件,合成借调部,2026-10,产量记录', people, [])
  const get = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/price-options?')) return { production_months: ['2026-10', '2026-11'], items: [{ id: 8, name: '合成借调部' }] } as never
    return { department_id: 8, production_month: '2026-10', scope: 'department', unit_price: '9.5000',
      price_id: 19, effective_period: '2026-10' } as never
  })
  const result = await quotePieceworkImport(imported, '2026-11', () => true)
  expect(vi.mocked(get).mock.calls.some(([path]) => path.includes('/quote?') && path.includes('period=2026-11') &&
    path.includes('production_month=2026-10') && path.includes('department_id=8'))).toBe(true)
  expect(result[0]?.lines[0]).toMatchObject({ department_id: 8, production_month: '2026-10', unit_price: '9.5000', price_id: 19 })
})

it('旧模板只用单价核对，系统价不一致或跨月未给月份时不生成预览', async () => {
  const imported = pieceworkImport(csv(), people, [])
  const get = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/price-options?')) return { production_months: ['2026-11'], items: [{ id: 8, name: '合成部门' }] } as never
    return { department_id: 8, production_month: '2026-11', scope: 'company', unit_price: '2.3457',
      price_id: 19, effective_period: '2026-10' } as never
  })
  await expect(quotePieceworkImport(imported, '2026-11', () => true)).rejects.toThrow(/第2行：文件单价与系统单价不一致/)
  get.mockResolvedValue({ production_months: ['2026-10', '2026-11'], items: [{ id: 8, name: '合成部门' }] } as never)
  await expect(quotePieceworkImport(imported, '2026-11', () => true)).rejects.toThrow(/第2行：请按原工资期明确填写/)
})

it('旧模板只有一个当前权限可见选项时也由后台核对真实部门和月份是否唯一', async () => {
  const imported = pieceworkImport(csv(), people, [])
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/price-options?') ?
    { production_months: ['2026-11'], items: [{ id: 8, name: '合成部门' }] } as never :
    { department_id: 8, production_month: '2026-11', scope: 'company', unit_price: '2.3456',
      price_id: 19, effective_period: '2026-10' } as never)
  const [entry] = await quotePieceworkImport(imported, '2026-11', () => true)
  expect(entry?.lines[0]).toMatchObject({ production_month: '2026-11', department_id: 8 })
  expect(importedLinePayload(entry!.lines[0]!)).toEqual({
    project: '合成项目', quantity: '250.125', unit: '件', source: '本月产量记录', unit_price: '2.3456', price_id: 19,
  })
})
