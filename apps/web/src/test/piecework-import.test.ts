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
  const imported = pieceworkImport(PIECEWORK_HEADERS.join(',')+'\nPW11,项目甲,4,件,合成借调部,2026-10,,产量记录', people, [])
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

const dividedOptions = {
  production_months: ['2026-11'], items: [{ id: 7, name: '合成部门甲' }, { id: 8, name: '合成部门乙' }],
  work_terms: [
    { production_month: '2026-11', start: '2026-11-01', end: '2026-11-15', department_ids: [7] },
    { production_month: '2026-11', start: '2026-11-21', end: '2026-11-30', department_ids: [7, 8] },
  ],
}
const dividedCsv = (...rows: string[]) => [PIECEWORK_HEADERS.join(','), ...rows].join('\n')

it('同月两段任职按工作开始日独立报价，数量可为0，保存时保留两段', async () => {
  const imported = pieceworkImport(dividedCsv(
    'PW11,合成项目,5,件,合成部门甲,2026-11,2026-11-01,原记录甲',
    'PW11,合成项目,0,件,合成部门甲,2026-11,2026-11-21,原记录乙',
  ), people, [{ employee_id: 11, id: 21 } as PieceworkVersion])
  const get = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/price-options?')) return dividedOptions as never
    const work_term = new URL('https://example.test'+path).searchParams.get('work_term')
    return { department_id: 7, production_month: '2026-11', work_term, scope: 'department', unit_price: '2.3456',
      price_id: 19, effective_period: '2026-11' } as never
  })
  const [entry] = await quotePieceworkImport(imported, '2026-11', () => true)
  expect(get.mock.calls.filter(([path]) => path.includes('/quote?')).map(([path]) => new URL('https://example.test'+path).searchParams.get('work_term')))
    .toEqual(['2026-11-01', '2026-11-21'])
  expect(entry?.expected_version_id).toBe(21)
  expect(entry?.lines.map(importedLinePayload)).toMatchObject([
    { work_term: '2026-11-01', department_id: 7, quantity: '5', source: '原记录甲' },
    { work_term: '2026-11-21', department_id: 7, quantity: '0', source: '原记录乙' },
  ])
})

it('两段各自只有一个部门时，报价使用对应部门，未填写的部门由后台重新核对', async () => {
  const imported = pieceworkImport(dividedCsv(
    'PW11,合成项目,5,件,,2026-11,2026-11-01,原记录甲',
    'PW11,合成项目,0,件,,2026-11,2026-11-21,原记录乙',
  ), people, [])
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/price-options?')) return { ...dividedOptions, work_terms: dividedOptions.work_terms.map(
      (term, index) => ({ ...term, department_ids: [7 + index] }),
    ) } as never
    const query = new URL('https://example.test'+path).searchParams
    return { department_id: Number(query.get('department_id')), production_month: '2026-11', work_term: query.get('work_term'),
      scope: 'department', unit_price: '2.3456', price_id: 19, effective_period: '2026-11' } as never
  })
  const [entry] = await quotePieceworkImport(imported, '2026-11', () => true)
  expect(entry?.lines.map(line => line.department_id)).toEqual([7, 8])
  for (const line of entry!.lines) {
    expect(importedLinePayload(line)).not.toHaveProperty('department_id')
  }
})

it.each([
  ['合成部门甲,2026-11,,原记录', '本段工作开始日'],
  ['合成部门甲,2026-11,2026-11-18,原记录', '本段工作开始日'],
  ['合成部门乙,2026-11,2026-11-01,原记录', '实际工作部门'],
])('原任期日期或实际工作部门不对应时停止报价：%s', async (row, message) => {
  const imported = pieceworkImport(dividedCsv(`PW11,合成项目,5,件,${row}`), people, [])
  const get = vi.spyOn(api, 'get').mockResolvedValue(dividedOptions as never)
  await expect(quotePieceworkImport(imported, '2026-11', () => true)).rejects.toThrow(new RegExp(`第2行：.*${message}`))
  expect(get.mock.calls.some(([path]) => path.includes('/quote?'))).toBe(false)
})

it('本段工作开始日须是实际存在的日期', () => {
  const content = dividedCsv('PW11,合成项目,5,件,合成部门甲,2026-02,2026-02-29,原记录')
  expect(() => pieceworkImport(content, people, [])).toThrow(/第2行的本段工作开始日须为有效日期/)
})

it('单任期不接受多填开始日，分段报价必须回传对应的开始日', async () => {
  const imported = pieceworkImport(dividedCsv('PW11,合成项目,5,件,合成部门甲,2026-11,2026-11-01,原记录'), people, [])
  const get = vi.spyOn(api, 'get').mockResolvedValue({ ...dividedOptions, work_terms: [] } as never)
  await expect(quotePieceworkImport(imported, '2026-11', () => true)).rejects.toThrow(/第2行：这个生产月不需分段/)
  get.mockImplementation(async path => path.includes('/price-options?') ? dividedOptions as never :
    { department_id: 7, production_month: '2026-11', scope: 'department', unit_price: '2.3456', price_id: 19, effective_period: '2026-11' } as never)
  await expect(quotePieceworkImport(imported, '2026-11', () => true)).rejects.toThrow(/第2行：本次报价与所选生产月份、工作日期或部门不一致/)
})
