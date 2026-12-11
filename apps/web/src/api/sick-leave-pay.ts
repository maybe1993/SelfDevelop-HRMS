import { api, ApiError } from './client'

const path = '/v1/payroll/sick-leave'

export type DurationMode = 'continuous' | 'calendar_year' | 'none'

export interface SickLeaveBand {
  service_from_months: number
  service_to_months: number | null
  duration_from_days: string
  duration_to_days: string | null
  pay_percent: string
}

export interface Page<T> { items: T[]; has_more: boolean }
export interface Region { code: string; name: string }
export interface Version { id: number; version: number; effective_from: string; reason: string }

export interface Rule extends Version {
  policy_code: string
  duration_mode: DurationMode
  bands: SickLeaveBand[]
}

export interface Assessment extends Version {
  employee_id: number
  service_months: number
  monthly_base: string
  source: string
}

export interface SickLeaveQuoteDay {
  date: string
  attendance_ref: string
  scheduled_minutes: number
  sick_minutes: number
  duration_mode: DurationMode | null
}

export interface SickLeaveReviewDay {
  date: string
  attendance_ref: string
  duration_mode: DurationMode
  duration_days: string | null
  duration_ref: string | null
  already_paid: string
  paid_ref: string
  item_codes: string[]
}

export interface SickLeaveDraft {
  can_review?: boolean
  status: 'pending' | 'applied'
  quote_ref: string
  reason: string | null
  days: SickLeaveQuoteDay[]
  items: { code: string; name: string; amount: string; type: string }[]
  review: { id: number; days: SickLeaveReviewDay[] } | null
  result: { target_pay: string; already_paid: string; adjustment: string } | null
}

type RuleInput = Omit<Rule, 'id' | 'version'> & { expected_version_id: number | null }
type AssessmentInput = Omit<Assessment, 'id' | 'version' | 'employee_id'> & { expected_version_id: number | null }
const assessments = (employee: number) => `${path}/employees/${employee}/assessments`

function confirmSavedVersion<T extends Version>(result: T | null | undefined,
    input: { effective_from: string; expected_version_id: number | null }, matches: (row: T) => boolean): T {
  if (!result || !Number.isSafeInteger(result.id) || result.id <= 0 || result.id === input.expected_version_id
    || !Number.isSafeInteger(result.version) || result.version < 1
    || (input.expected_version_id === null ? result.version !== 1 : result.version < 2)
    || result.effective_from !== input.effective_from || !matches(result)) {
    throw new ApiError(502, { code: 'INCOMPLETE_RESPONSE', message: '暂时无法确认病假工资资料是否保存。' })
  }
  return result
}

export const sickLeavePayApi = {
  savePayrollReview: (detail: number, input: {
    quote_ref: string
    expected_version_id: number | null
    days: SickLeaveReviewDay[]
  }) => api.post<{ id: number; version: number; quote_ref: string }>(`/v1/payroll/details/${detail}/sick-leave-review`, input),
  regions: (offset: number) => api.get<Page<Region>>(`${path}/regions?offset=${offset}&limit=100`),
  rules: (region: string, offset: number) =>
    api.get<Page<Rule>>(`${path}/rules?policy_code=${encodeURIComponent(region)}&offset=${offset}&limit=25`),
  assessments: (employee: number, offset: number) =>
    api.get<Page<Assessment>>(`${assessments(employee)}?offset=${offset}&limit=25`),
  saveRule: async (input: RuleInput) => confirmSavedVersion(await api.post<Rule>(`${path}/rules`, input), input,
    row => row.policy_code === input.policy_code && row.duration_mode === input.duration_mode
      && Array.isArray(row.bands) && row.bands.length === input.bands.length),
  saveAssessment: async (employee: number, input: AssessmentInput) =>
    confirmSavedVersion(await api.post<Assessment>(assessments(employee), input), input,
      row => row.employee_id === employee && row.service_months === input.service_months),
}
