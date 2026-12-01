import { api, ApiError } from './client'

export interface NativeWageItem { item_id: number; name: string; amount: string; item_type_label: string; is_annual_candidate: boolean; needs_original_detail: boolean; message: string }
export interface NativeAdjustment { id: number; adjust_type_label: string; amount: string; tax_effect: string; status_label: string }
export interface NativeAdoption { record_id: number; period: string | null; concentrated_amount: string | null; snapshot_matches: boolean; message: string }
export interface NativeWage {
  can_select_for_opening?: boolean; can_confirm_no_annual_income?: boolean; annual_item_candidate_ids?: number[]
  detail_id: number; task_id: number; period: string; status_label: string; gross_pay: string; net_pay: string
  original_tax: { income_tax: string; si_employee: string; hf_employee: string }; native_snapshot_digest: string
  items: NativeWageItem[]; adjustments: NativeAdjustment[]; annual_adoptions: NativeAdoption[]
  issues: { code: string; message: string }[]; candidate_annual_amount: string | null; no_annual_income: null; message: string
}
export interface NativeSources {
  employee_id: number; year: number; plan_id: number; plan_version: number; plan_digest: string
  opening: { through_period: string; paid_annual: string }; native_read_revision: string; status: 'REVIEW_REQUIRED' | 'NEEDS_REVIEW'
  months: { period: string; wages: NativeWage[] }[]; wage_count: number
  excluded_wages: { detail_id: number; period: string; message: string }[]
  read_only: true; confirmation_saved: false; message: string
}
const id = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value > 0
const text = (value: unknown) => typeof value === 'string' && value.trim().length > 0
const money = (value: unknown) => typeof value === 'string' && /^-?\d+(?:\.\d{1,4})?$/.test(value)
const period = (value: unknown) => typeof value === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(value)
const digest = (value: unknown) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)
const incomplete = () => new ApiError(409, { code: 'ANNUAL_OPENING_REVIEW_REQUIRED', message: '原工资清单没有完整显示，请刷新后再核对。' })

export async function loadNativeSources(employee: number, year: number): Promise<NativeSources> {
  const r = await api.get<NativeSources>(`/v1/hr/employees/${employee}/annual-opening-sources/native?year=${year}`)
  if (!r || r.employee_id !== employee || r.year !== year || !id(r.plan_id) || !id(r.plan_version)
    || !digest(r.plan_digest) || !digest(r.native_read_revision) || !r.opening || !period(r.opening.through_period)
    || !(r.opening.through_period.startsWith(`${year}-`) || r.opening.through_period === `${year - 1}-12`)
    || !money(r.opening.paid_annual) || r.opening.paid_annual.startsWith('-') || r.read_only !== true || r.confirmation_saved !== false
    || !['REVIEW_REQUIRED', 'NEEDS_REVIEW'].includes(r.status) || !text(r.message)
    || !Number.isSafeInteger(r.wage_count) || r.wage_count < 0 || !Array.isArray(r.months) || !Array.isArray(r.excluded_wages)) throw incomplete()
  const wages: NativeWage[] = []
  for (const month of r.months) {
    if (!month || !period(month.period) || !month.period.startsWith(`${year}-`) || month.period > r.opening.through_period || !Array.isArray(month.wages) || !month.wages.length) throw incomplete()
    for (const w of month.wages) {
      if (!w || !id(w.detail_id) || !id(w.task_id) || w.period !== month.period || !text(w.status_label) || !text(w.message)
        || !money(w.gross_pay) || !money(w.net_pay) || !w.original_tax || !Object.values(w.original_tax).every(money)
        || !['income_tax', 'si_employee', 'hf_employee'].every(key => Object.hasOwn(w.original_tax, key))
        || !digest(w.native_snapshot_digest) || w.no_annual_income !== null
        || (w.candidate_annual_amount !== null && !money(w.candidate_annual_amount))
        || !Array.isArray(w.items) || !Array.isArray(w.adjustments) || !Array.isArray(w.annual_adoptions) || !Array.isArray(w.issues)
        || w.items.some(i => !i || !id(i.item_id) || !text(i.name) || !money(i.amount) || !text(i.item_type_label)
          || typeof i.is_annual_candidate !== 'boolean' || typeof i.needs_original_detail !== 'boolean' || !text(i.message))
        || w.adjustments.some(a => !a || !id(a.id) || !text(a.adjust_type_label) || !money(a.amount) || !money(a.tax_effect) || !text(a.status_label))
        || w.annual_adoptions.some(a => !a || !id(a.record_id) || (a.period !== null && !period(a.period))
          || (a.concentrated_amount !== null && !money(a.concentrated_amount)) || typeof a.snapshot_matches !== 'boolean' || !text(a.message))
        || w.issues.some(i => !i || !text(i.code) || !text(i.message))) throw incomplete()
      wages.push(w)
    }
  }
  const itemIds = wages.flatMap(w => w.items.map(i => i.item_id))
  if (wages.length !== r.wage_count || new Set(wages.map(w => w.detail_id)).size !== wages.length
    || new Set(r.months.map(m => m.period)).size !== r.months.length || new Set(itemIds).size !== itemIds.length
    || r.excluded_wages.some(w => !w || !id(w.detail_id) || !period(w.period) || !text(w.message)
      || wages.some(v => v.detail_id === w.detail_id))) throw incomplete()
  return r
}

// 保留原金额，仅去掉分位之后多余的0；不用浮点数改动工资金额。
export const sourceMoney = (value: string | null) => value === null ? '待逐项核对' : value.replace(/(\.\d{2})0+$/, '$1')
export const sourceMonth = (value: string) => `${value.slice(0, 4)}年${Number(value.slice(5))}月`
