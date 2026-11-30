import { api, ApiError } from './client'
export interface AnnualPlan {
  id: number; employee_id: number; year: number; version: number
  month_ratios: { month: number; ratio: string }[] | '***'
  reason: string; salary_source_changed: boolean
}
interface History { employee_id: number; year: number; total: number; configuration_token: string; items: AnnualPlan[] }
export const annualPlanError = (message: string) => new ApiError(409, { code: 'ANNUAL_PLAN_CHANGED', message })
export async function loadAnnualPlans(employee: number, year: number): Promise<History> {
  let first: History | undefined
  const items: AnnualPlan[] = []
  for (let page = 1; ; page++) {
    const r = await api.get<History>(`/v1/hr/employees/${employee}/annual-payment-plans?year=${year}&page=${page}&page_size=100`)
    if (r.employee_id !== employee || r.year !== year || !Number.isSafeInteger(r.total) || r.total < 0 || !Array.isArray(r.items)
      || !/^[0-9a-f]{64}$/.test(r.configuration_token)) throw annualPlanError('年度计划未读完整，请重新读取。')
    if (!first) first = r
    if (first.total !== r.total || first.configuration_token !== r.configuration_token || (!r.items.length && items.length < r.total))
      throw annualPlanError('年度计划有变化，请重新读取后核对。')
    items.push(...r.items)
    if (items.length > r.total || new Set(items.map(i => i.id)).size !== items.length || items.some(i => i.employee_id !== employee || i.year !== year))
      throw annualPlanError('年度计划未读完整，请重新读取。')
    if (items.length === r.total) return { ...first, items }
  }
}
// 以百万分之一的百分数计算，避免填写比例时产生浮点误差。
export function percentUnits(value: string): bigint {
  if (!/^\d{1,3}(\.\d{1,6})?$/.test(value)) throw annualPlanError('请填写大于0且不超过100%的比例，最多六位小数。')
  const [whole, fraction = ''] = value.split('.')
  const units = BigInt(whole) * 1000000n + BigInt(fraction.padEnd(6, '0'))
  if (units <= 0n || units > 100000000n) throw annualPlanError('各月比例须大于0且不超过100%。')
  return units
}
export const ratioValue = (units: bigint) => `${units / 100000000n}.${(units % 100000000n).toString().padStart(8, '0')}`
