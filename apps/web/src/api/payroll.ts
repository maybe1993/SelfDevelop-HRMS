/**
 * 薪资管理 API。
 *
 * 契约对齐 app/api/payroll.py；金额一律字符串传输（后端 Decimal 序列化），
 * 前端不做浮点运算——展示用字符串，避免 0.1+0.2 类精度事故。
 */

import { api } from './client'

export interface SalaryScheme {
  id: number
  code: string
  name: string
  version: string
  status: string
  effective_from: string
  description: string | null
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

export interface PayrollTask {
  id: number
  period: string
  status: 'draft' | 'calculated' | 'locked' | 'void' | string
  status_label: string
  employee_count: number
  total_net: string | null
  total_tax: string | null
  locked_at: string | null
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
  items: PayslipItem[]
  adjustments: { type: string; amount: string; reason: string | null }[]
}

export const payrollApi = {
  /* ---- 方案 ---- */
  listSchemes: () => api.get<SalaryScheme[]>('/v1/payroll/schemes'),
  createScheme: (body: {
    code: string
    name: string
    effective_from: string
    description?: string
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
    },
  ) => api.post<SalaryItem>(`/v1/payroll/schemes/${schemeId}/items`, body),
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

  /* ---- 算薪任务 ---- */
  calculate: (body: { scheme_id: number; period: string }) =>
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
