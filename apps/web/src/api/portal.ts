/**
 * 员工端自助 API（契约对齐 app/api/employee.py + 已有 my 端点）。
 */

import { api } from './client'

export interface MyAttendanceSummary {
  period: string
  summary: {
    worked_days: number
    absent_days: number
    missing_punch_days: number
    late_minutes: number
    early_leave_minutes: number
    ot_hours: number
  }
  days: {
    work_date: string
    standard_minutes: number | null
    actual_minutes: number | null
    ot_minutes: number
    late_minutes: number | null
    is_absent: boolean
    is_missing_punch: boolean
    exceptions: string | null
  }[]
}

export interface MyRequest {
  instance_id: number
  business_type: string
  title: string
  status: string
  submitted_at: string | null
}

export interface TodoItem {
  node_id: number
  instance_id: number
  business_type: string
  node_name: string
  applicant_id: number
  form: Record<string, unknown>
  submitted_at: string | null
}

export interface MyContract {
  contract_no: string
  contract_type: string
  start_date: string
  end_date: string | null
  days_left: number | null
  terminated: boolean
}

export interface MyTraining {
  enrollment_id: number
  course_name: string
  plan_title: string
  training_date: string
  location: string | null
  status: string
  score: number | null
}

/** W11：员工端可报名培训 */
export interface TrainingCatalogItem {
  plan_id: number
  title: string
  course_name: string
  description: string | null
  duration_hours: string
  training_date: string
  location: string | null
  capacity: number
  enrolled: number
  seats_left: number
  enrolled_by_me: boolean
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

export const portalApi = {
  attendanceSummary: (period: string) =>
    api.get<MyAttendanceSummary>(`/v1/my/attendance/summary?period=${period}`),

  createRequest: (body: {
    request_type: string
    title: string
    detail?: Record<string, unknown>
  }) =>
    api.post<{ instance_id: number; status: string; message: string; idempotent?: boolean }>(
      '/v1/my/requests',
      body,
    ),
  myRequests: () => api.get<MyRequest[]>('/v1/my/requests'),
  requestDetail: (instanceId: number) =>
    api.get<{
      instance_id: number
      business_type: string
      status: string
      form: Record<string, unknown>
      nodes: { node_key: string; name: string; status: string }[]
      timeline: { action: string; actor_id: number; comment: string | null; at: string | null }[]
    }>(`/v1/my/requests/${instanceId}`),

  todo: () => api.get<TodoItem[]>('/v1/my/todo'),
  actTodo: (nodeId: number, body: { action: 'approve' | 'reject'; comment?: string }) =>
    api.post<{ instance_id: number; status: string; message: string }>(
      `/v1/my/todo/${nodeId}/act`,
      body,
    ),

  contracts: () => api.get<MyContract[]>('/v1/my/contracts'),
  training: () => api.get<MyTraining[]>('/v1/my/training'),

  /** W11：可报名培训目录 */
  trainingCatalog: () => api.get<TrainingCatalogItem[]>('/v1/my/training/catalog'),
  /** W11：员工自主报名 */
  selfEnroll: (planId: number) =>
    api.post<{ enrollment_id: number; message: string; idempotent?: boolean }>(
      `/v1/my/training/catalog/${planId}/self-enroll`,
    ),
}

export const REQUEST_TYPE_LABEL: Record<string, string> = {
  leave: '请假',
  overtime: '加班',
  punch_correction: '补卡',
}

export const FLOW_STATUS_LABEL: Record<string, { text: string; color: string }> = {
  draft: { text: '草稿', color: 'default' },
  pending: { text: '审批中', color: 'blue' },
  approved: { text: '已通过', color: 'green' },
  rejected: { text: '已驳回', color: 'red' },
  cancelled: { text: '已撤回', color: 'default' },
}
