import type { DailyPunctuality } from '../utils/attendance'
import type { StepFieldAccess } from '../utils/approval-step-fields'
import type { LeaveProof } from './leave-proofs'
import type { CoveragePart, CoverageLine } from './insurance'
/**
 * 员工端自助 API（契约对齐 app/api/employee.py + 已有 my 端点）。
 */

import { api } from './client'

export interface CalendarInterval {
  start_date: string
  end_date: string
  start_minute: number
  end_minute: number
}

export interface MyCalendarRecords {
  period: string
  punches: { work_date: string; punch_minute: number; punch_type: string; local_timezone?: string; occurred_at?: string }[]
  leave: CalendarInterval[]
  overtime: CalendarInterval[]
}

export interface MyAttendanceSummary {
  schedule?: { work_date: string; shift_id: number; shift_name: string }[]
  locked_periods?: { start_date: string; end_date: string }[]
  pending_recalculation_days?: number
  period: string
  summary: {
    worked_days: number
    absent_days: number
    missing_punch_days: number
    late_minutes: number
    early_leave_minutes: number
    actual_late_minutes?: number | null
    ot_hours: number
  }
  days: (DailyPunctuality & {
    attendance_result?: import('../utils/attendance').ExemptAttendanceResult | null
    raw_attendance?: import('../utils/attendance').ExemptAttendanceResult
    needs_recalculation?: boolean
    work_date: string
    standard_minutes: number | null
    outing_minutes?: number | null
  trip_minutes?: number | null
    outing_message?: string | null
    actual_minutes: number | null
    ot_minutes: number
    overtime_compensation?: import('../utils/overtime-compensation').OvertimeCompensation | null

    early_leave_minutes?: number | null
    late_minutes: number | null
    is_absent: boolean
    is_missing_punch: boolean
    exceptions: string | null
  })[]
}

export interface MyRequest {
  can_resubmit?: boolean
  resubmit_message?: string
  leave_days?: string | null
  makeup_applied?: boolean
  makeup_revoked?: boolean
  instance_id: number
  business_type: string
  title: string
  status: string
  submitted_at: string | null
}

export type TodoAction = 'approve' | 'reject' | 'reject_to_applicant'
export type FieldChanges = Record<string, string | number | boolean | null>
export interface TodoItemW16 {
  leave_type_label?: string
  proof_submitted?: boolean
  field_access?: StepFieldAccess
  node_type?: string
  can_reject_to_applicant?: boolean
  reject_strategy?: string
  step_notes?: {node_name: string; note: string; at: string}[]
  proof?: LeaveProof | null
  can_act?: boolean
  content_hidden?: boolean
  hidden_content_labels?: string[]
  review_message?: string | null
  node_id: number
  instance_id: number
  business_type: string
  node_name: string
  applicant_id: number
  applicant_name?: string
  group_pending?: number
  need_all_or?: string
  form: Record<string, unknown>
  submitted_at: string | null
}

export type TodoItem = TodoItemW16

export interface MakeupTimeOptions {
  timezone: string | null
  status: 'legacy' | 'unique' | 'repeated' | 'nonexistent'
  options: { value: 'first' | 'second'; local_time: string }[]
}

export function makeupTargetText(form: TodoItem['form']): string {
  const occurrence = (value: unknown) => value === 'first' ? '（第一次出现）' : value === 'second' ? '（第二次出现）' : ''
  if (typeof form.work_date !== 'string') return '旧申请缺少排班日期，请由 HR 核对'
  if (typeof form.out_date === 'string') {
    return `排班日期 ${form.work_date}，上班 ${String(form.date ?? '')} ${String(form.time ?? '')}${occurrence(form.time_occurrence)}，下班 ${form.out_date} ${String(form.out_time ?? '')}${occurrence(form.out_time_occurrence)}`
  }
  const kind = form.punch_type === 'punch_out' ? '下班卡' : '上班卡'
  if (form.correct_existing) {
    const basis = form._makeup_target as { original_minute?: number } | undefined
    const original = basis?.original_minute
    const previous = original === undefined ? '' :
      `原卡 ${original >= 1440 ? '次日 ' : ''}${String(Math.floor(original % 1440 / 60)).padStart(2, '0')}:${String(original % 60).padStart(2, '0')}，`
    return `排班日期 ${form.work_date}，更正${kind}，${previous}申请时刻 ${String(form.date ?? '')} ${String(form.time ?? '')}${occurrence(form.time_occurrence)}，原因 ${String(form.note ?? '')}`
  }
  return `排班日期 ${form.work_date}，实际打卡 ${String(form.date ?? '')} ${String(form.time ?? '')}${occurrence(form.time_occurrence)}（${kind}）`
}

export interface MyInsurance { effective_month: string; coverage: Record<CoveragePart, CoverageLine>; si_employee: string | null; hf_employee: string | null }
export interface MyContract {
  id?: number
  contract_version?: string
  contract_category?: string
  signed_date?: string | null
  probation_months?: number | null
  remark?: string | null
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
  lecturer?: string | null
  duration_hours: string
  training_date: string
  location: string | null
  capacity: number
  enrolled: number
  seats_left: number
  enrolled_by_me: boolean
  approval_required: boolean
  reservation_status: 'held' | null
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

export interface MakeupHints {
  allow_both?: boolean
  allow_correction?: boolean
  visible: boolean
  start?: string
  end?: string
  pending?: boolean
  days: { work_date: string; missing_punch: boolean; late_minutes: number; early_leave_minutes: number }[]
}

export interface SalaryAdjustmentBasis {
  effective_date: string
  salary_kind: 'monthly' | 'annual'
  expected_salary_version: string
}
export interface PersonnelOptions {
  departments: { id: number; name: string }[]
  positions: { id: number; name: string; department_id: number | null }[]
}

export interface CompLeaveInfo {
  require_proof?: boolean
  id:number; key:string; name:string; balance_unit?:'hour'|'day'; balance_step?: string | number | null
  remaining_amount?: string | number | null; allow_overdraft?:boolean; overdraft_limit?: string | number | null
}
export interface PersonalLeaveType {
  require_proof?: boolean
  key:string; name:string; special_kind:'normal'|'compensatory'; balance_unit:'hour'|'day'
  balance_step:string|number|null; allow_overdraft:boolean; overdraft_limit:string|number
  balance_state:'available'|'unlimited'|'review'|'not_granted'; remaining_amount:string|number|null
}
export const portalApi = {
  leaveTypes:(onDate?:string)=>api.get<{on_date:string;items:PersonalLeaveType[];note:string|null}>('/v1/my/leave-types'+(onDate?'?'+new URLSearchParams({on_date:onDate}):'')),
  compLeaveTypes: (onDate?: string) => api.get<{on_date:string;items:CompLeaveInfo[]}>('/v1/my/comp-leave-types' + (onDate ? '?' + new URLSearchParams({on_date:onDate}) : '')),
  insurance: (period: string) => api.get<MyInsurance>('/v1/my/insurance-coverage?effective_month=' + encodeURIComponent(period)),
  salaryAdjustmentBasis: (date: string) => api.get<SalaryAdjustmentBasis>(
    '/v1/my/salary-adjust-basis?effective_date=' + encodeURIComponent(date),
  ),
  personnelOptions: (department?: number) => api.get<PersonnelOptions>(
    '/v1/my/personnel-options' + (department ? `?department_id=${department}` : ''),
  ),
  makeupHints: () => api.get<MakeupHints>('/v1/my/makeup-hints'),
  makeupTimeOptions: (work_date: string, actual_date: string, time: string) => api.get<MakeupTimeOptions>(
    '/v1/my/makeup-time-options?' + new URLSearchParams({work_date, actual_date, time}),
  ),
  attendanceCalendar: (period: string) =>
    api.get<MyCalendarRecords>(`/v1/my/attendance/calendar?period=${period}`),
  attendanceSummary: (period: string) =>
    api.get<MyAttendanceSummary>(`/v1/my/attendance/summary?period=${period}`),

  createRequest: (body: {
    request_id?: string
    request_type: string
    title: string
    detail?: Record<string, unknown>
  }) =>
    api.post<{ instance_id: number; status: string; message: string; idempotent?: boolean }>(
      '/v1/my/requests',
      body,
    ),
  myRequests: () => api.get<MyRequest[]>('/v1/my/requests'),
  myRequestsPage: (page: number) => api.get<{
    total: number; page: number; page_size: number; items: MyRequest[]
  }>(`/v1/my/requests/page?page=${page}&page_size=50`),
  requestDetail: (instanceId: number) =>
    api.get<{
      instance_id: number
      business_type: string
      status: string
      form: Record<string, unknown>
      can_resubmit?: boolean
      resubmit_message?: string
      salary_adjust_effect?: { salary_kind: string; new_amount: string | number; effective_date: string; profile_id: number } | null
      require_proof?: boolean
      proof?: LeaveProof | null
      contract_effect?: { operation: string; source_contract_no: string | null; result_contract_no: string | null;
        before_terms: Record<string, unknown> | null; after_terms: Record<string, unknown> | null } | null
      personnel_effect?: { status: string; effective_date: string | null; last_work_date?: string | null; last_pay_date?: string | null; message: string } | null
      nodes: { node_key: string; name: string; status: string }[]
      timeline: { action: string; actor_id: number; comment: string | null; at: string | null }[]
    }>(`/v1/my/requests/${instanceId}`),

  todo: () => api.get<TodoItem[]>('/v1/my/todo'),
  actTodo: (nodeId: number, body: { action: TodoAction; comment?: string; field_updates?: FieldChanges }) =>
    api.post<{ instance_id: number; status: string; message: string }>(
      `/v1/my/todo/${nodeId}/act`,
      body,
    ),

  /** W16：撤回（无审批动作时） */
  withdrawRequest: (instanceId: number, comment?: string) =>
    api.post<{ instance_id: number; status: string; message: string }>(
      `/v1/my/requests/${instanceId}/withdraw`, { comment },
    ),
  /** W16：催办（1 小时限频） */
  urgeRequest: (instanceId: number, comment?: string) =>
    api.post<{ instance_id: number; message: string }>(
      `/v1/my/requests/${instanceId}/urge`, { comment },
    ),
  /** W16：被驳回后重新提交 */
  resubmitRequest: (instanceId: number, detail?: Record<string, unknown>) =>
    api.post<{ instance_id: number; status: string; message: string }>(
      `/v1/my/requests/${instanceId}/resubmit`, { detail: detail ?? {} },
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

  /* ---- W13 反馈⑫⑬：员工端考试 ---- */

  /** 我的考试：按计划取试卷题目（不含答案）+ 最近一次成绩 + 允许次数（W14 反馈⑩） */
  getMyExam: (planId: number) =>
    api.get<{
      plan_id: number
      plan_title: string
      paper_id: number
      paper_title: string
      question_count: number
      questions: {
        id: number
        question_type: string
        stem: string
        options: string[] | null
      }[]
      /** W14 反馈⑩：允许考试次数（0=不限）与剩余 */
      max_exam_attempts?: number
      attempts_used?: number | null
      attempts_left?: number | null
      passing_score: number
      exam_passed: boolean
      extra_attempts: number
      last_attempt: import('./training').TrainingExamResult | null
    }>(`/v1/my/training/catalog/${planId}/exam`),

  /** 交卷（后端判分） */
  submitMyExam: (
    planId: number,
    body: { answers: Record<string, string>; duration_seconds?: number },
  ) =>
    api.post<import('./training').TrainingExamResult & { message: string }>(`/v1/my/training/catalog/${planId}/exam/submit`, body),
}

export const REQUEST_TYPE_LABEL: Record<string, string> = {
  leave: '请假',
  overtime: '加班',
  punch_correction: '补卡',
  business_trip: '出差',
  outing: '外出',
  compensatory: '调休',
}

export const FLOW_STATUS_LABEL: Record<string, { text: string; color: string }> = {
  draft: { text: '草稿', color: 'default' },
  pending: { text: '审批中', color: 'blue' },
  approved: { text: '已通过', color: 'green' },
  rejected: { text: '已驳回', color: 'red' },
  cancelled: { text: '已撤回', color: 'default' },
}
