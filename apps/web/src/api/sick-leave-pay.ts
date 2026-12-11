import { api } from './client'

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

type RuleInput = Omit<Rule, 'id' | 'version'> & { expected_version_id: number | null }
type AssessmentInput = Omit<Assessment, 'id' | 'version' | 'employee_id'> & { expected_version_id: number | null }
const assessments = (employee: number) => `${path}/employees/${employee}/assessments`

export const sickLeavePayApi = {
  regions: (offset: number) => api.get<Page<Region>>(`${path}/regions?offset=${offset}&limit=100`),
  rules: (region: string, offset: number) =>
    api.get<Page<Rule>>(`${path}/rules?policy_code=${encodeURIComponent(region)}&offset=${offset}&limit=25`),
  assessments: (employee: number, offset: number) =>
    api.get<Page<Assessment>>(`${assessments(employee)}?offset=${offset}&limit=25`),
  saveRule: (input: RuleInput) => api.post<Rule>(`${path}/rules`, input),
  saveAssessment: (employee: number, input: AssessmentInput) => api.post<Assessment>(assessments(employee), input),
}
