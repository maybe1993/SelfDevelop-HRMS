import { api, ApiError } from './client'
export interface AnnualPlan {
  id: number; employee_id: number; year: number; version: number
  month_ratios: { month: number; ratio: string }[] | '***'
  reason: string; salary_source_changed: boolean
  opening_balance?: OpeningInput | '***' | null
  prior_confirmed?: boolean
}
export interface AnnualPriorReview {
  plan_id: number
  version: number
  start: string
  end: string
  concentrated_total: string
  review_token: string
}
export interface OpeningLine { period: string; category: string; amount: string; label: string; tax_treatment: string }
export interface OpeningInput { through_period: string; paid_annual: string; pending_deductions: OpeningLine[] }
interface History { employee_id: number; year: number; total: number; configuration_token: string; items: AnnualPlan[]; amounts_hidden?: boolean; opening_required?: boolean; opening_locked?: boolean; legacy_through?: string | null; prior_reviews?: AnnualPriorReview[] }
export const annualPlanError = (message: string) => new ApiError(409, { code: 'ANNUAL_PLAN_CHANGED', message })

function hasCompletePriorReviews(value: AnnualPriorReview[] | undefined) {
  return value === undefined || (Array.isArray(value) && value.every(review =>
    review && Number.isSafeInteger(review.plan_id) && review.plan_id > 0
    && Number.isSafeInteger(review.version) && review.version > 0
    && typeof review.start === 'string' && !!review.start
    && typeof review.end === 'string' && !!review.end
    && typeof review.concentrated_total === 'string' && !!review.concentrated_total
    && typeof review.review_token === 'string' && !!review.review_token)
    && new Set(value.map(review => review.plan_id)).size === value.length)
}

export async function loadAnnualPlans(employee: number, year: number): Promise<History> {
  let first: History | undefined
  const items: AnnualPlan[] = []
  for (let page = 1; ; page++) {
    const r = await api.get<History>(`/v1/hr/employees/${employee}/annual-payment-plans?year=${year}&page=${page}&page_size=100`)
    if (r.employee_id !== employee || r.year !== year || !Number.isSafeInteger(r.total) || r.total < 0 || !Array.isArray(r.items)
      || !/^[0-9a-f]{64}$/.test(r.configuration_token) || !hasCompletePriorReviews(r.prior_reviews)) {
      throw annualPlanError('年度计划未读完整，请重新读取。')
    }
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

const money = (value: string) => {
  if (!/^\d+(\.\d{0,2})?$/.test(value)) throw annualPlanError('接续金额请核对到分，没有的项目请明确填写0。')
  const [whole, fraction = ''] = value.split('.')
  return `${whole.replace(/^0+(?=\d)/, '')}.${fraction.padEnd(2, '0')}`
}
export function openingInput(value: OpeningInput): OpeningInput {
  return { through_period: value.through_period, paid_annual: money(value.paid_annual), pending_deductions: value.pending_deductions.map(r => ({
    period: r.period, category: r.category, amount: money(r.amount), label: r.label.trim(), tax_treatment: r.tax_treatment,
  })) }
}
export function checkedOpening(value: OpeningInput | null): OpeningInput | null {
  if (!value) return null
  const normalized = openingInput(value)
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(normalized.through_period)) throw annualPlanError('请选择接续月份。')
  for (const r of normalized.pending_deductions) {
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(r.period) || r.period > normalized.through_period || !r.label || !r.category || !r.tax_treatment)
      throw annualPlanError('请完整核对待扣款原月份、项目、说明及原核定处理方式。')
  }
  return normalized
}
