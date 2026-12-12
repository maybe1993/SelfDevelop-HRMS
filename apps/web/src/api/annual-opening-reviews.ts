import { api, ApiError } from './client'
import type { NativeSources, NativeWage } from './annual-opening-sources'

export interface OpeningReview {
  id: number; year: number; version: number; plan_id: number; plan_digest: string; opening_digest: string; digest: string
  previous_id: number | null; previous_digest: string | null; request_key: string; reason: string; created_by: number; created_at: string
  opening: { through_period: string; paid_annual: string }; months: { period: string; amount: string; wage_count: number }[]
  status: 'SAVED' | 'CURRENT' | 'NEEDS_REVIEW' | 'OTHER_OPENING' | 'PENDING_EXTERNAL_DOCUMENTS' | 'AWAITING_UPLOADERS'; message: string
  external_documents_pending: boolean; is_current_plan: boolean; matches_current_opening: boolean; payroll_integration: boolean
}
export interface OpeningExternalMonth {
  period: string; amount: string; wage_count: number; source: 'external' | 'system_preferred'
}
export interface OpeningReviewState {
  employee_id: number; year: number; plan_id: number | null; plan_version: number | null; plan_digest: string | null
  opening: { through_period: string; paid_annual: string } | null; opening_digest: string | null; native_read_revision: string | null
  expected_previous_digest: string | null; configuration_token: string | null; can_save: boolean; total: number; items: OpeningReview[]
  status: 'OPENING_REQUIRED' | 'PENDING_EXTERNAL_DOCUMENTS' | 'NEEDS_REVIEW' | 'NEEDS_ORIGINAL_WAGES' | 'REVIEW_REQUIRED'
  external_documents_pending: boolean; payroll_integration: boolean; message: string
  adoption_available?: boolean; external_months?: OpeningExternalMonth[]
  my_periods?: string[]; pending_uploaders?: number
}
export interface ReviewConfirmation { detail_id: number; expected_snapshot_digest: string; item_ids: number[]; no_annual_income: boolean; reason: string; reference: string }
export interface OpeningReviewCreate {
  plan_id: number; plan_digest: string; expected_configuration_token: string; native_read_revision: string
  expected_previous_digest: string | null; confirmations: ReviewConfirmation[]; request_key: string; reason: string
  adopt_for_payroll?: true
}
export interface OpeningReviewSaved { id: number; idempotent: boolean; review: OpeningReview; payroll_integration: boolean; message: string }
const id = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v > 0
const text = (v: unknown) => typeof v === 'string' && !!v.trim()
const digest = (v: unknown) => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v)
const money = (v: unknown) => typeof v === 'string' && /^\d+\.\d{2}$/.test(v)
export const reviewDisplayTime = (value: string) => value.replace(/(\.\d{3})\d+/, '$1')
const period = (v: unknown) => typeof v === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(v)
const units = (v: string) => { if (!/^\d+(\.\d{1,4})?$/.test(v)) throw reviewError(); const [whole, fraction = ''] = v.split('.'); return BigInt(whole) * 10000n + BigInt(fraction.padEnd(4, '0')) }
export const reviewError = (message = '核对资料未读完整，请重新读取后再处理。', code = 'ANNUAL_OPENING_REVIEW_REQUIRED') => new ApiError(409, { code, message })
function validRow(row: OpeningReview, year: number) {
  if (!row || !id(row.id) || row.year !== year || !id(row.version) || !id(row.plan_id) || !id(row.created_by)
    || !digest(row.plan_digest) || !digest(row.opening_digest) || !digest(row.digest) || !text(row.request_key) || !text(row.reason)
    || !text(row.created_at) || !Number.isFinite(Date.parse(reviewDisplayTime(row.created_at))) || !row.opening || !period(row.opening.through_period)
    || !(row.opening.through_period.startsWith(`${year}-`) || row.opening.through_period === `${year - 1}-12`) || !money(row.opening.paid_annual)
    || !Array.isArray(row.months) || row.months.some(m => !m || !period(m.period) || !m.period.startsWith(`${year}-`)
      || m.period > row.opening.through_period || !money(m.amount) || !id(m.wage_count))
    || new Set(row.months.map(m => m.period)).size !== row.months.length
    || !['SAVED', 'CURRENT', 'NEEDS_REVIEW', 'OTHER_OPENING', 'PENDING_EXTERNAL_DOCUMENTS', 'AWAITING_UPLOADERS'].includes(row.status) || !text(row.message)
    || [row.external_documents_pending, row.is_current_plan, row.matches_current_opening].some(v => typeof v !== 'boolean')
    || typeof row.payroll_integration !== 'boolean' || (row.payroll_integration && !row.months.length)
    || (row.status === 'AWAITING_UPLOADERS' && (row.payroll_integration || !row.months.length))) return false
  if (row.version === 1 ? row.previous_id !== null || row.previous_digest !== null : !id(row.previous_id) || !digest(row.previous_digest)) return false
  return row.months.reduce((n, m) => n + units(m.amount), 0n) === units(row.opening.paid_annual)
}
export async function loadOpeningReviews(employee: number, year: number, page = 1, pageSize = 10): Promise<OpeningReviewState> {
  const r = await api.get<OpeningReviewState>(`/v1/hr/employees/${employee}/annual-opening-sources/reviews?year=${year}&page=${page}&page_size=${pageSize}`)
  if (!r || r.employee_id !== employee || r.year !== year || typeof r.can_save !== 'boolean' || typeof r.external_documents_pending !== 'boolean'
    || typeof r.payroll_integration !== 'boolean' || !text(r.message) || !['OPENING_REQUIRED', 'PENDING_EXTERNAL_DOCUMENTS', 'NEEDS_REVIEW', 'NEEDS_ORIGINAL_WAGES', 'REVIEW_REQUIRED'].includes(r.status)
    || !Number.isSafeInteger(r.total) || r.total < 0 || !Array.isArray(r.items)
    || r.items.length !== Math.min(pageSize, Math.max(r.total - (page - 1) * pageSize, 0))
    || r.items.some(row => !validRow(row, year)) || new Set(r.items.map(row => row.id)).size !== r.items.length
    || (r.expected_previous_digest !== null && !digest(r.expected_previous_digest))) throw reviewError()
  if (r.status === 'OPENING_REQUIRED') {
    if (r.opening !== null || r.opening_digest !== null || r.native_read_revision !== null || r.can_save
      || (r.plan_id === null ? r.plan_version !== null || r.plan_digest !== null : !id(r.plan_id) || !id(r.plan_version) || !digest(r.plan_digest))) throw reviewError()
  } else if (!id(r.plan_id) || !id(r.plan_version) || !digest(r.plan_digest) || !digest(r.opening_digest) || !digest(r.native_read_revision)
    || !r.opening || !period(r.opening.through_period) || !money(r.opening.paid_annual)
    || !(r.opening.through_period.startsWith(`${year}-`) || r.opening.through_period === `${year - 1}-12`)) throw reviewError()
  if (r.can_save ? r.status !== 'REVIEW_REQUIRED' || r.external_documents_pending || !digest(r.configuration_token) : r.configuration_token !== null) throw reviewError()
  if ((r.adoption_available !== undefined && (typeof r.adoption_available !== 'boolean' || r.adoption_available !== r.can_save))
    || (r.adoption_available === true && r.external_months === undefined)) throw reviewError()
  if (r.external_months !== undefined) {
    if (!Array.isArray(r.external_months) || (r.can_save && r.external_months.length > 0 && r.adoption_available !== true)
      || r.external_months.some(month => !month || !r.opening
      || !period(month.period) || !month.period.startsWith(`${year}-`) || month.period > r.opening.through_period
      || !money(month.amount) || !id(month.wage_count)
      || (month.source !== 'external' && (month.source !== 'system_preferred' || units(month.amount) !== 0n)))
      || new Set(r.external_months.map(month => month.period)).size !== r.external_months.length) throw reviewError()
  }
  if (r.my_periods !== undefined || r.pending_uploaders !== undefined) {
    const through = r.opening?.through_period
    if (!through || !Array.isArray(r.my_periods) || !r.my_periods.length
      || typeof r.pending_uploaders !== 'number' || !Number.isSafeInteger(r.pending_uploaders) || r.pending_uploaders < 0
      || r.my_periods.some((month, index, months) => !period(month) || !month.startsWith(`${year}-`)
        || month > through || (index > 0 && month <= months[index - 1]))
      || (r.can_save && r.my_periods.some(month => !r.external_months?.some(external => external.period === month && external.source === 'external')))) {
      throw reviewError()
    }
  }
  return r
}
export function checkedReviewWages(state: OpeningReviewState, native: NativeSources): NativeWage[] {
  if (!state.can_save || state.status !== 'REVIEW_REQUIRED' || native.status !== 'REVIEW_REQUIRED' || !state.opening
    || native.employee_id !== state.employee_id || native.year !== state.year || native.plan_id !== state.plan_id
    || native.plan_version !== state.plan_version || native.plan_digest !== state.plan_digest || native.native_read_revision !== state.native_read_revision
    || native.opening.through_period !== state.opening.through_period || units(native.opening.paid_annual) !== units(state.opening.paid_annual)) {
    throw reviewError('计划或原工资已变化，请重新读取后核对。')
  }
  const wages = native.months.flatMap(m => m.wages)
  for (const w of wages) {
    const candidates = w.annual_item_candidate_ids
    if (typeof w.can_select_for_opening !== 'boolean' || typeof w.can_confirm_no_annual_income !== 'boolean' || !Array.isArray(candidates)
      || candidates.some(v => !id(v)) || new Set(candidates).size !== candidates.length
      || JSON.stringify([...candidates].sort((a, b) => a - b)) !== JSON.stringify(w.items.filter(i => i.is_annual_candidate).map(i => i.item_id).sort((a, b) => a - b))
      || (w.can_select_for_opening && (w.issues.length > 0 || w.annual_adoptions.length > 0 || (candidates.length === 0 && !w.can_confirm_no_annual_income)))
      || (candidates.length > 0 && (w.candidate_annual_amount === null || w.can_confirm_no_annual_income))
      || (candidates.length === 0 && w.candidate_annual_amount !== null)) throw reviewError()
  }
  const selectable = wages.filter(w => w.can_select_for_opening)
  if (state.adoption_available === true) {
    const months = state.external_months
    if (!months) throw reviewError()
    const systemPeriods = new Set(native.months.map(month => month.period))
    if (months.some(month => systemPeriods.has(month.period) !== (month.source === 'system_preferred'))) {
      throw reviewError('系统工资和外部原件的月份对不上，请重新读取后核对。')
    }
    const external = months.filter(month => month.source === 'external')
    if (!selectable.length && !external.length) throw reviewError('没有可用于本次核对的原工资，请先补齐原资料，不能按0保存。')
    const systemTotal = selectable.reduce((total, wage) => {
      const amount = wage.items.filter(item => item.is_annual_candidate).reduce((sum, item) => {
        const original = units(item.amount)
        if (original % 100n !== 0n) throw reviewError('系统工资的年度款金额精度需要核对，请先核对原项目。')
        return sum + original
      }, 0n)
      if (wage.candidate_annual_amount !== null && amount !== units(wage.candidate_annual_amount)) throw reviewError()
      return total + amount
    }, 0n)
    const total = external.reduce((sum, month) => sum + units(month.amount), systemTotal)
    if (total !== units(state.opening.paid_annual)) {
      const cents = (total / 100n).toString().padStart(3, '0')
      const amount = `${cents.slice(0, -2)}.${cents.slice(-2)}`
      throw reviewError(`可计入的年度款合计${amount}元，与计划已发年度款${state.opening.paid_annual}元不一致，请核对原资料和计划金额。`)
    }
  } else if (!selectable.length) {
    throw reviewError('没有可用于本次补录的原工资，请先补齐原资料，不能按0保存。')
  }
  return wages
}
export async function saveOpeningReview(employee: number, year: number, body: OpeningReviewCreate, allowPartial = false): Promise<OpeningReviewSaved> {
  const r = await api.post<OpeningReviewSaved>(`/v1/hr/employees/${employee}/annual-opening-sources/reviews?year=${year}`, body)
  if (!r || !id(r.id) || typeof r.idempotent !== 'boolean' || typeof r.payroll_integration !== 'boolean' || !text(r.message)
    || !validRow(r.review, year) || r.review.payroll_integration !== r.payroll_integration
    || (r.review.status === 'AWAITING_UPLOADERS'
      ? !allowPartial || body.adopt_for_payroll !== true
      : r.payroll_integration !== (body.adopt_for_payroll === true))
    || r.review.id !== r.id || r.review.plan_id !== body.plan_id || r.review.plan_digest !== body.plan_digest
    || r.review.request_key !== body.request_key || r.review.previous_digest !== body.expected_previous_digest) {
    throw reviewError('提交结果暂时没有完整返回，请重试本次提交以确认原记录，不要重复另存。', 'ANNUAL_OPENING_RESPONSE_INCOMPLETE')
  }
  return r
}
