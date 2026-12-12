import type { SalaryAttendancePeriod } from '../components/SalaryAttendanceDates'
import type { SalaryRateBasis } from '../components/SalaryRateExplanation'
/**
 * 薪资管理 API。
 *
 * 契约对齐 app/api/payroll.py；金额一律字符串传输（后端 Decimal 序列化），
 * 前端不做浮点运算——展示用字符串，避免 0.1+0.2 类精度事故。
 */

import { api } from './client'
import type { PieceworkExplanation } from './piecework'
import type { AnnualExplanation } from '../components/AnnualPayExplanation'

export type SalaryDayCountMode = 'fixed_21_75' | 'calendar_days' | 'workdays' | 'scheduled_days'

export interface SchemeWorkCalendar {
  id: number
  name: string
}

export interface SalaryScheme {
  id: number
  code: string
  name: string
  version: string
  status: string
  effective_from: string
  description: string | null
  day_count_mode?: SalaryDayCountMode
  daily_work_hours?: string
  work_calendar_id?: number | null
  work_calendar_name?: string | null
}

export interface SalaryItem {
  id: number
  code: string
  name: string
  formula: string
  item_type: 'income' | 'deduction' | 'statistical' | 'tax'
  calc_order: number
  taxable: boolean
  allow_negative: boolean
}

export interface ValidateProblem {
  code: string
  name: string
  message: string
}

/** W11：公式变量目录分组（可视化名称 = 前缀_中文名） */
export interface VariableEntry { code: string; label: string; name: string }
export interface VariableGroup { group: string; items: VariableEntry[] }

export interface PayrollTask {
  attendance_needs_refresh?: boolean
  attendance_message?: string | null
  id: number
  period: string
  status: 'draft' | 'calculated' | 'locked' | 'void' | string
  reopen_followup?: boolean
  status_label: string
  employee_count: number
  total_net: string | null
  total_tax: string | null
  locked_at: string | null
  whole_task_visible?: boolean
  locked_by_login?: string | null
}

export interface MyPayslip {
  payslip_id: number
  detail_id: number
  period: string
  status: string
  issued_at: string | null
  acknowledged: boolean
  gross_pay: string
  si_employee: string
  hf_employee: string
  tax: string
  net_pay: string
  final_net_pay: string
}

export interface PayslipItem {
  code: string
  name: string
  amount: string
  item_type: string
  formula: string | null
}

export interface MyPayslipDetail extends MyPayslip {
  attendance_period?: SalaryAttendancePeriod | null
  salary_rate_explanation?: SalaryRateBasis | null
  annual_explanation?: AnnualExplanation | null
  piecework_explanation?: PieceworkExplanation | null
  attendance_explanation?: { processing_kind?: 'public' | 'closing'; absent_minutes?: number; absence_payroll_effect?: string | null; absence_tax_income_reduction?: string | null; public_minutes?: number; unproved_minutes?: number; version: number; days: number; actual_minutes: number; exempt_leave_minutes: number; deducted_leave_minutes: number } | null
  tax_explanation?: { month_tax: string; cumulative_taxable: string; cumulative_tax_due: string; cumulative_tax_paid_before: string; tax_rate: string; quick_deduction: string } | null
  items: PayslipItem[]
  adjustments: { type: string; amount: string; reason: string | null }[]
}

export const payrollApi = {
  /* ---- 方案 ---- */
  listSchemes: () => api.get<SalaryScheme[]>('/v1/payroll/schemes'),
  listSchemeWorkCalendars: () => api.get<SchemeWorkCalendar[]>('/v1/payroll/scheme-work-calendars'),
  createScheme: (body: {
    code: string
    name: string
    version?: string
    effective_from: string
    description?: string
    day_count_mode: SalaryDayCountMode
    daily_work_hours?: string | number
    work_calendar_id?: number
  }) => api.post<SalaryScheme>('/v1/payroll/schemes', body),
  listItems: (schemeId: number) =>
    api.get<SalaryItem[]>(`/v1/payroll/schemes/${schemeId}/items`),
  createItem: (
    schemeId: number,
    body: {
      code: string
      name: string
      formula: string
      item_type: string
      calc_order: number
      taxable?: boolean
      allow_negative?: boolean
    },
  ) => api.post<SalaryItem>(`/v1/payroll/schemes/${schemeId}/items`, body),
  /** W11：修改薪资项（草稿方案） */
  updateItem: (
    schemeId: number,
    itemId: number,
    body: {
      name?: string
      formula?: string
      item_type?: string
      calc_order?: number
      taxable?: boolean
      allow_negative?: boolean
    },
  ) => api.put<{ message: string }>(`/v1/payroll/schemes/${schemeId}/items/${itemId}`, body),
  /** W11：删除薪资项（被引用时后端拒绝并指出引用方） */
  deleteItem: (schemeId: number, itemId: number) =>
    api.delete<{ message: string }>(`/v1/payroll/schemes/${schemeId}/items/${itemId}`),
  /** W11：公式变量目录（按来源分组、带可视化名称，如 考勤_工作日加班分钟） */
  variableCatalog: () =>
    api.get<VariableGroup[]>('/v1/payroll/variable-catalog'),
  validate: (schemeId: number) =>
    api.post<{ valid: boolean; message: string; problems?: ValidateProblem[] }>(
      `/v1/payroll/schemes/${schemeId}/validate`,
    ),
  publish: (schemeId: number) =>
    api.post<{
      scheme_id: number
      status: string
      message: string
      idempotent: boolean
    }>(`/v1/payroll/schemes/${schemeId}/publish`),
  /* W12 用户反馈②：取消发布（published → draft） */
  unpublish: (schemeId: number) =>
    api.post<{
      scheme_id: number
      status: string
      message: string
    }>(`/v1/payroll/schemes/${schemeId}/unpublish`),

  /* ---- 算薪任务 ---- */
  calculate: (body: { scheme_id: number; period: string; employee_ids?: number[] }) =>
    api.post<{
      task_id: number
      period: string
      status: string
      employee_count: number
      total_net: string
      total_tax: string
      reused_task: boolean
      message: string
    }>('/v1/payroll/calculate', body),
  lock: (taskId: number) =>
    api.post<{
      task_id: number
      status: string
      message: string
      idempotent: boolean
    }>(`/v1/payroll/tasks/${taskId}/lock`),
  listTasks: (period?: string) => {
    const qs = period ? `?period=${period}` : ''
    return api.get<PayrollTask[]>(`/v1/payroll/tasks${qs}`)
  },

  /* ---- 工资条（HR 发放 / 员工自查）---- */
  issueTaskPayslips: (taskId: number) =>
    api.post<{ issued: number; skipped: number; message: string }>(
      `/v1/payroll/tasks/${taskId}/issue-payslips`,
    ),
  issuePayslip: (detailId: number) =>
    api.post<{ message: string; already_issued: boolean }>(
      `/v1/payroll/details/${detailId}/payslip`,
    ),
  myPayslips: () => api.get<MyPayslip[]>('/v1/payroll/my/payslips'),
  myPayslipDetail: (detailId: number) =>
    api.get<MyPayslipDetail>(`/v1/payroll/my/payslips/${detailId}`),
  acknowledge: (detailId: number) =>
    api.post<{ message: string; acknowledged: boolean }>(
      `/v1/payroll/my/payslips/${detailId}/acknowledge`,
    ),
}
