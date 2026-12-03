/**
 * 社保福利 API（契约对齐 app/api/insurance.py）。
 *
 * 金额/比例一律字符串传输（后端 Decimal），前端不做浮点运算。
 */

import { api } from './client'

export interface SiRate {
  kind: string
  kind_label: string
  employee_rate: string
  employer_rate: string
  base_floor: string
  base_ceiling: string
}

export interface SiPolicy {
  id: number
  code: string
  name: string
  effective_from: string
  status: string
  rates: SiRate[]
}

export interface Enrollment {
  id: number
  employee_id: number
  employee_name: string
  employee_no: string
  policy_id: number
  policy_name: string
  effective_from: string
  effective_to: string | null
  declared_base: string
  base_year: number
  status: string
}

export interface InsurancePreviewRow {
  employee_id: number
  employee_name: string
  employee_no: string
  ok: boolean
  problem?: string
  policy_name?: string
  base_used?: string | null
  si_base?: string | null
  hf_base?: string | null
  si_employee?: string
  si_employer?: string
  hf_employee?: string
  hf_employer?: string
  employee_total?: string
  employer_total?: string
  items?: Record<string, string>
}

export type CoveragePart = 'si' | 'hf'
export type CoverageStatus = 'active' | 'stopped' | 'missing'
export const coverageLabels: Record<CoverageStatus, string> = { active: '参缴', stopped: '已停缴', missing: '待核对' }
export interface CoverageLine { status: CoverageStatus; review_message?: string; policy_name?: string | null; declared_base?: string | null; base_used?: string | null }
export interface InsuranceChangeLine { component: CoveragePart; status: 'active' | 'stopped'; policy_id?: number; policy_name?: string; declared_base?: string }
export interface InsuranceChanges {
  employee_id: number; effective_month: string; configuration_token: string
  coverage: Record<CoveragePart, CoverageLine>
  items: { id: number; effective_month: string; reason: string; components: InsuranceChangeLine[]; created_at: string }[]
}
export const insuranceApi = {
  changes: (employee: number, month: string) => api.get<InsuranceChanges>(
    '/v1/insurance/monthly-changes?' + new URLSearchParams({ employee_id: String(employee), effective_month: month })),
  saveChanges: (body: { employee_id: number; effective_month: string; request_id: string; expected_configuration_token: string;
    reason: string; components: InsuranceChangeLine[] }) => api.post<{ id: number; idempotent: boolean; message: string }>('/v1/insurance/monthly-changes', body),
  listPolicies: () => api.get<SiPolicy[]>('/v1/insurance/policies'),
  createPolicy: (body: {
    policy: { code: string; name: string; effective_from: string; remark?: string }
    rates: {
      kind: string
      employee_rate: string
      employer_rate: string
      base_floor: string
      base_ceiling: string
    }[]
  }) => api.post<{ policy_id: number; message: string }>('/v1/insurance/policies', body),
  /** W11：修改政策（名称/状态/费率） */
  updatePolicy: (
    policyId: number,
    body: {
      name?: string
      remark?: string
      status?: string
      rates?: {
        kind: string
        employee_rate?: string
        employer_rate?: string
        base_floor?: string
        base_ceiling?: string
      }[]
    },
  ) => api.put<{ policy_id: number; message: string }>(`/v1/insurance/policies/${policyId}`, body),
  /** W11：删除政策（被参保引用时后端拒绝） */
  deletePolicy: (policyId: number) =>
    api.delete<{ message: string }>(`/v1/insurance/policies/${policyId}`),
  listEnrollments: (employeeId?: number) => {
    const qs = employeeId ? `?employee_id=${employeeId}` : ''
    return api.get<Enrollment[]>(`/v1/insurance/enrollments${qs}`)
  },
  createEnrollment: (body: {
    employee_id: number
    policy_id: number
    effective_from: string
    declared_base: string
    remark?: string
  }) => api.post<{ enrollment_id: number; message: string }>(
    '/v1/insurance/enrollments',
    body,
  ),
  closeEnrollment: (enrollmentId: number, effectiveTo: string) =>
    api.post<{ message: string; idempotent: boolean }>(
      `/v1/insurance/enrollments/${enrollmentId}/close?effective_to=${effectiveTo}`,
    ),
  previewMonth: (period: string) =>
    api.post<InsurancePreviewRow[]>(`/v1/insurance/preview?period=${period}`),
}

export interface SupplementalCoverage {
  id: number
  employee_id: number
  kind: string
  insurer: string
  start_date: string
  end_date: string
}

const coveragePath = '/v1/insurance/supplemental-coverage'
export const supplementalCoverageApi = {
  list: (employeeId: number, page: number) =>
    api.get<{ items: SupplementalCoverage[]; total: number }>(coveragePath + '?employee_id=' + employeeId + '&page=' + page),
  save: (values: Omit<SupplementalCoverage, 'id'> & { request_id: string }) =>
    api.post<SupplementalCoverage>(coveragePath, values),
}
