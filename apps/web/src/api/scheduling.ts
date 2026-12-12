import type { DailyPunctuality } from '../utils/attendance'
export type PublicDailyBasis = { execution_name: string; rule_version_id: number; day_version_id: number; event_id: number; calculation: { candidate_minutes: number; after_cap_minutes: number; after_step_minutes: number; trial_minutes: number; reduced_minutes: number; reason: string }; coverage: { intervals?: number[][]; deducted_leave_minutes: number; sources?: { record_id: number; instance_id: number; status: string }[] }; basis: string }
/**
 * 排班与日考勤 API 客户端。
 *
 * 字段名与后端 ShiftOut / DailyOut 保持一致（apps/api/app/api/scheduling.py）。
 */
import { api } from './client'

export interface ShiftWarningCheck {
  scope: string; total: number; exceeded: number; needs_review: number; truncated: boolean; reason?: string
  items: { kind: string; employee_id: number; employee_name: string; employee_no: string
    start_date: string; end_date: string; status: string; known_hours: string | null
    threshold_hours: string | null; issues: string[]; message?: string; rule_name: string; rule_version: number | null }[]
}

export interface Shift {
  id: number
  code: string
  name: string
  /** 相对 00:00 的分钟数；>1440 表示跨日 */
  start_minute: number
  end_minute: number
  /** W13 反馈①：时间归属日 0=当天 1=后一天 -1=前一天 */
  start_day_offset: number
  end_day_offset: number
  standard_minutes: number
  crosses_midnight: boolean
  break_start_minute: number | null
  break_end_minute: number | null
  late_tolerance_minutes: number
  early_tolerance_minutes: number
  status: string
  /** W11 班次类型：fixed固定/flexible弹性/free不定时/rest休 */
  shift_kind?: string
  flexible_minutes?: number
  punch_required?: boolean
  /** W11 多班段：[{start:"09:00",end:"12:00",kind:"work|rest",punch:"required|optional"}] */
  segments?: { start: string; end: string; kind: string; punch?: string }[] | null
  remark?: string | null
  schedule_warning_check?: ShiftWarningCheck | null
}

/** W11：员工假期类型配置 */
export interface LeaveTypeConfig {
  balance_unit?: 'hour' | 'day' | null
  balance_step?: number | string | null
  allow_overdraft?: boolean
  overdraft_limit?: number | string | null
  id: number
  key: string
  name: string
  paid: boolean
  unit: string
  annual_quota: string | null
  quota_mode: string
  allow_half_day: boolean
  /** W12 用户反馈⑪：假期规则 */
  gender_limit?: string
  min_unit?: string
  max_continuous_days?: number
  advance_notice_days?: number
  require_proof?: boolean
  /** W13 反馈③④⑤⑥：额度计算方式 / 调休 / 公休 */
  quota_calc_mode?: string
  annual_tenure_rules?: { years: number; days: number }[] | null
  special_kind?: string
  ot_type_scope?: string | null
  ot_to_leave_ratio?: number
  comp_expiry_mode?: 'rolling_months'|'period_end'|'year_end'|'designated_month'
  comp_expiry_month?: number | null
  comp_expiry_anchor_year?: number | null
  expiry_months?: number
  is_public_rest?: boolean
  remark: string | null
  status: string
}

export interface DailyAttendance extends DailyPunctuality {
  attendance_result?: import('../utils/attendance').ExemptAttendanceResult | null
  raw_attendance?: import('../utils/attendance').ExemptAttendanceResult
  needs_recalculation?: boolean
  recalculation_message?: string | null
  id: number
  employee_id: number
  work_date: string
  standard_minutes: number
  outing_minutes?: number | null
  trip_minutes?: number | null
  actual_minutes: number
  workday_ot_minutes: number
  restday_ot_minutes: number
  holiday_ot_minutes: number
  late_minutes: number
  early_leave_minutes: number
  is_absent: boolean
  is_missing_punch: boolean
  exceptions: string | null
}

/** W11：全员考勤记录行 */
export interface RecordRow extends DailyPunctuality {
  raw_punctuality?: DailyPunctuality
  attendance_result?: import('../utils/attendance').ExemptAttendanceResult | null
  raw_attendance?: import('../utils/attendance').ExemptAttendanceResult
  outing_minutes?: number | null
  trip_minutes?: number | null
  needs_recalculation?: boolean
  recalculation_message?: string | null
  id: number
  employee_id: number
  employee_name: string
  employee_no: string
  department_name: string | null
  work_date: string
  standard_minutes: number
  actual_minutes: number
  workday_ot_minutes: number
  restday_ot_minutes: number
  holiday_ot_minutes: number
  late_minutes: number
  early_leave_minutes: number
  leave_minutes: number
  is_absent: boolean
  is_missing_punch: boolean
  exceptions: string | null
}

/** W12 用户反馈⑫：考勤专项记录行（加班/出差/外出/调休） */
export interface SpecialRecordRow {
  id: number
  employee_id: number
  employee_name: string
  employee_no: string
  special_type: string
  special_type_label: string
  start_date: string
  end_date: string
  start_time: string
  end_time: string
  hours: number | null
  destination: string | null
  reason: string | null
  status: string
}

/** W12 用户反馈⑬：日报行详情 */
export interface PunchSelection {
  side: string
  expected_minute: number
  selected_minute: number
  source: string
  record_id: number
}

interface OvertimeDailyBasis {
  name: string
  version: number
  raw_minutes: number
  effective_minutes: number
  basis: string
  approval_minutes?: number
  approval_intervals?: [number, number][]
  punch_minutes?: number
  punch_intervals?: [number, number][]
  punch_selection?: { interval: number[]; cards: PunchSelection[] }[]
  punch_duration_selection?: PunchSelection[]
}

export interface RecordDetail {
  record: RecordRow & {
    normal_time_basis?: { mode: 'schedule' | 'paired_punches'; intervals: [number, number][]; unpaired: boolean }
      | { policy:'daily-elapsed-time-v1'; attendance_source?:'schedule'|'paired_punches'; local_timezone:string; standard_minutes:number; actual_minutes:number } | null
    overtime_compensation?: import('../utils/overtime-compensation').OvertimeCompensation | null; public_basis?: { execution_name: string; execution_version_id: number; day: { coverage: { public_minutes: number; punch_public_overlap_minutes: number } } } | null; trip_basis?: PublicDailyBasis | null; outing_basis?: PublicDailyBasis | null; shift_name: string | null; punch_selection_basis?: PunchSelection[] | null; overtime_basis?: OvertimeDailyBasis | null; day_ownership_basis?: { basis: string } | null }
  punches: {
    id: number
    punch_type: string
    time: string
    local_timezone?: string
    occurred_at?: string
    source_system: string
    manually_corrected: boolean
    remark: string | null
    revoked_at?: string | null
    revoke_reason?: string | null
    can_revoke?: boolean
    paired_makeup?: boolean
    replaced?: boolean
  }[]
  leaves: {
    id: number
    leave_type: string
    leave_type_label?: string
    start_date?: string
    end_date?: string
    start_time: string
    end_time: string
    status: string
    reason: string | null
  }[]
  specials: {
    id: number
    special_type: string
    special_type_label: string
    hours: number | null
    destination: string | null
    reason: string | null
  }[]
  /** W13 反馈⑦：按单据类型分开的明细（各自字段不同） */
  specials_by_type?: {
    overtime: { id: number; start_time: string; end_time: string; hours: number | null; reason: string | null }[]
    business_trip: { id: number; start_date: string; end_date: string; destination: string | null; reason: string | null }[]
    outing: { id: number; start_time: string; end_time: string; destination: string | null; reason: string | null }[]
    compensatory: { id: number; start_date: string; end_date: string; hours: number | null; reason: string | null }[]
  }
}

interface ShiftWriteBody {
  code: string
  name: string
  start_minute: number
  end_minute: number
  /** W13 反馈①：时间归属日 0=当天 1=后一天 -1=前一天 */
  start_day_offset?: number
  end_day_offset?: number
  break_start_minute?: number | null
  break_end_minute?: number | null
  late_tolerance_minutes?: number
  early_tolerance_minutes?: number
  shift_kind?: string
  flexible_minutes?: number
  punch_required?: boolean
  segments?: { start: string; end: string; kind: string; punch?: string }[] | null
}

interface LeaveTypeWriteBody {
  balance_unit?: 'hour' | 'day' | null
  balance_step?: number | string | null
  allow_overdraft?: boolean
  overdraft_limit?: number | string | null
  key: string
  name: string
  paid?: boolean
  unit?: string
  annual_quota?: number | null
  quota_mode?: string
  allow_half_day?: boolean
  /** W12 用户反馈⑪：假期规则 */
  gender_limit?: string
  min_unit?: string
  max_continuous_days?: number
  advance_notice_days?: number
  require_proof?: boolean
  /** W13 反馈③④⑤⑥ */
  quota_calc_mode?: string
  annual_tenure_rules?: { years: number; days: number }[] | null
  special_kind?: string
  ot_type_scope?: string | null
  ot_to_leave_ratio?: number
  comp_expiry_mode?: 'rolling_months'|'period_end'|'year_end'|'designated_month'
  comp_expiry_month?: number | null
  comp_expiry_anchor_year?: number | null
  expiry_months?: number
  is_public_rest?: boolean
  remark?: string
}

export interface OvertimeRuleRow {
  /** 服务器确认该账号可维护整条规则；缺少确认时只读。 */
  can_manage?: boolean
  id: number
  code: string
  name: string
  rule_type: string
  min_minutes: number
  round_minutes: number
  pay_mode: string
  ratio: number
  compensatory_ratio: number
  need_approval: boolean
  /** W14 反馈④：每人每月加班时长上限（分钟），0=不限 */
  max_minutes_per_month?: number
  status: string
  remark: string | null
  /** W15 加班规则 v2（复刻 iHR360 文档） */
  scope_type?: string
  scope_values?: number[] | null
  judge_mode?: string
  punch_window_start_min?: number
  punch_window_end_min?: number
  overlap_punch_required?: boolean
  step_minutes?: number
  max_minutes_per_day?: number
  belong_mode?: string
  fixed_belong_mode?: string
  type_judge?: string
  carry_mode?: string
  min_apply_hours?: number
  apply_in_advance_days?: number
  apply_max_defer_days?: number
  max_minutes_per_week?: number
  show_month_accumulate?: boolean
  rest_deduct_mode?: string
  rest_when?: string
  rest_deduct_scope?: string
  rest_fixed_segments?: string[][] | null
  rest_reduce_full_minutes?: number
  rest_reduce_deduct_minutes?: number
  business_trip_punch_mode?: string
  effective_date?: string | null
}

/** W15：加班规则写请求体（v1 必填 + v2 可选） */
export interface OvertimeRuleWriteBody {
  code: string
  name: string
  rule_type: string
  min_minutes: number
  round_minutes: number
  pay_mode: string
  ratio: number
  compensatory_ratio: number
  need_approval: boolean
  max_minutes_per_month?: number
  remark?: string
  scope_type?: string
  scope_values?: number[] | null
  judge_mode?: string
  punch_window_start_min?: number
  punch_window_end_min?: number
  overlap_punch_required?: boolean
  step_minutes?: number
  max_minutes_per_day?: number
  belong_mode?: string
  fixed_belong_mode?: string
  type_judge?: string
  carry_mode?: string
  min_apply_hours?: number
  apply_in_advance_days?: number
  apply_max_defer_days?: number
  max_minutes_per_week?: number
  show_month_accumulate?: boolean
  rest_deduct_mode?: string
  rest_when?: string
  rest_deduct_scope?: string
  rest_fixed_segments?: string[][] | null
  rest_reduce_full_minutes?: number
  rest_reduce_deduct_minutes?: number
  business_trip_punch_mode?: string
  effective_date?: string | null
}

export interface MonthlyReportRow {
  uses_daily_closing?: boolean
  stored_summary_available?: boolean
  attendance_result?: { actual_days: number; late_minutes: number; early_leave_minutes: number; absent_days: number; missing_punch_days: number } | null
  raw_actual_days?: number
  needs_refresh?: boolean
  refresh_message?: string | null
  employee_id: number
  employee_name: string
  employee_no: string
  department_name: string | null
  period: string
  should_come_days: number
  actual_days: number
  workday_ot_minutes: number
  restday_ot_minutes: number
  holiday_ot_minutes: number
  late_minutes: number
  early_leave_minutes: number
  actual_late_minutes?: number | null
  actual_early_leave_minutes?: number | null
  absent_days: number
  missing_punch_days: number
  leave_days_by_type?: Record<string, number>
  leave_type_labels?: Record<string, string>
}

export interface LeaveQuotaRow {
  on_date?: string
  expired_unused_minutes?: string | null
  balance_unit?: 'hour' | 'day'
  granted_amount?: string | number
  used_amount?: string | number
  reserved_amount?: string | number
  remaining_amount?: string | number
  employee_name?: string
  id: number
  employee_id: number
  leave_type: string
  leave_type_label: string
  year: number
  granted_days: number
  used_days: number
  reserved_days: number
  remaining_days: number
  source: string
  remark: string | null
}

export interface CreditHistory {
  on_date?: string
  expired_unused_minutes?: string | null
  items: CompCredit[]
}
export interface CompCredit {
  expired_unused_minutes?: string | null
  id:number; work_date:string; changed_minutes:string; credited_minutes:string; created_at:string; expires_on?:string | null
  rule_name:string | null; rule_version:number | null; effective_minutes:number | null; compensatory_ratio:string | number | null
}
export interface QuotaReview {
  quota_id: number; year: number; granted_days: string; used_days: string; reserved_days: string
  managed_used_days: string; managed_reserved_days: string; preview_token: string
  needs_review: boolean; last_confirmed_days: string | null
  records: { id: number; start_date: string; end_date: string; start_minute: number; end_minute: number; recorded_days: string }[]
  reviews: { id: number; actor_id: number; actor_name: string; created_at: string; historical_days: string; before_used_days: string; after_used_days: string; reason: string }[]
}

export const schedulingApi = {
  recalculationStatus: (start: string, end: string) => api.get<{ pending_count: number; items: { employee_name: string; work_date: string; message: string }[] }>(`/v1/attendance/recalculation-status?start_date=${start}&end_date=${end}`),
  listShifts: () => api.get<Shift[]>('/v1/attendance/shifts'),

  createShift: (body: ShiftWriteBody) => api.post<Shift>('/v1/attendance/shifts', body),

  /** W11：修改班次 */
  updateShift: (shiftId: number, body: ShiftWriteBody) =>
    api.put<Shift>(`/v1/attendance/shifts/${shiftId}`, body),

  /** W11：停用班次 */
  deleteShift: (shiftId: number) =>
    api.delete<{ message: string; schedule_warning_check?: ShiftWarningCheck }>(`/v1/attendance/shifts/${shiftId}`),

  /** W14 反馈②：重新启用已停用班次 */
  enableShift: (shiftId: number) =>
    api.post<{ id: number; message: string; idempotent?: boolean; schedule_warning_check?: ShiftWarningCheck }>(
      `/v1/attendance/shifts/${shiftId}/enable`, {},
    ),

  /** W11：假期类型配置 */
  listLeaveTypes: () => api.get<LeaveTypeConfig[]>('/v1/attendance/leave-types'),
  createLeaveType: (body: LeaveTypeWriteBody) =>
    api.post<{ id: number; message: string }>('/v1/attendance/leave-types', body),
  updateLeaveType: (typeId: number, body: LeaveTypeWriteBody) =>
    api.put<{ id: number; message: string }>(`/v1/attendance/leave-types/${typeId}`, body),
  deleteLeaveType: (typeId: number) =>
    api.delete<{ message: string }>(`/v1/attendance/leave-types/${typeId}`),

  /** W11：全员考勤记录总表 */
  records: (qs: string) =>
    api.get<{ total: number; items: RecordRow[] }>(`/v1/attendance/records?${qs}`),

  /* ---- W12 用户反馈⑫⑬：分类记录 + 日报详情 ---- */

  /** 请假记录（管理端） */
  leaves: (qs: string) =>
    api.get<{ total: number; items: SpecialRecordRow[] }>(`/v1/attendance/leaves?${qs}`),

  /** 考勤专项记录（加班/出差/外出/调休，按类型查询） */
  specialRecords: (qs: string) =>
    api.get<{ total: number; items: SpecialRecordRow[] }>(`/v1/attendance/special-records?${qs}`),

  /** 日报行详情（打卡/请假/专项明细聚合） */
  recordDetail: (recordId: number) =>
    api.get<RecordDetail>(`/v1/attendance/records/${recordId}/detail`),

  revokeMakeup: (punchId: number, reason: string) =>
    api.post<{ message: string }>(`/v1/attendance/punch-records/${punchId}/revoke-makeup`, { reason }),

  /* ---- W13 反馈④⑤⑨⑩ ---- */

  /** 假期额度账本 */
  leaveQuotas: (qs: string) =>
    api.get<{ items: LeaveQuotaRow[] }>(`/v1/attendance/leave-quotas?${qs}`),
  overtimeCredits: (id:number) => api.get<CreditHistory>(`/v1/attendance/leave-quotas/${id}/overtime-credits`),
  previewQuotaReview: (id: number) => api.get<QuotaReview>(`/v1/attendance/leave-quotas/${id}/review`),
  confirmQuotaReview: (id: number, body: { preview_token: string; historical_days: string; reason: string }) =>
    api.post<{ id: number; idempotent: boolean; message: string }>(`/v1/attendance/leave-quotas/${id}/review`, body),
  /** 手工/固定发放额度 */
  grantQuotas: (body: {
    year: number
    items: { employee_id: number; leave_type: string; granted_days: number; remark?: string }[]
  }) => api.post<{ count: number; message: string }>('/v1/attendance/leave-quotas/grant', body),
  /** 按司龄自动计算年假额度 */
  calcAnnualQuota: (year: number) =>
    api.post<{ count: number; message: string }>(
      `/v1/attendance/leave-quotas/calculate-annual?year=${year}`,
    ),

  /** 考勤月报 */
  monthlyReport: (period: string, keyword?: string) => {
    const qs = new URLSearchParams({ period })
    if (keyword) qs.set('keyword', keyword)
    return api.get<{ period: string; items: MonthlyReportRow[] }>(
      `/v1/attendance/monthly-report?${qs.toString()}`,
    )
  },
  /** 生成/刷新月报（幂等） */
  generateMonthlyReport: (period: string) =>
    api.post<{ count: number; period: string; message: string }>(
      `/v1/attendance/monthly-report/generate?period=${period}`,
    ),

  /** 加班规则 */
  overtimeRules: () => api.get<OvertimeRuleRow[]>('/v1/attendance/overtime-rules'),
  createOvertimeRule: (body: OvertimeRuleWriteBody) =>
    api.post<{ id: number; message: string }>('/v1/attendance/overtime-rules', body),
  updateOvertimeRule: (ruleId: number, body: OvertimeRuleWriteBody) =>
    api.put<{ id: number; message: string }>(`/v1/attendance/overtime-rules/${ruleId}`, body),
  disableOvertimeRule: (ruleId: number) =>
    api.delete<{ message: string }>(`/v1/attendance/overtime-rules/${ruleId}`),
  enableOvertimeRule: (ruleId: number) =>
    api.post<{ id: number; message: string }>(`/v1/attendance/overtime-rules/${ruleId}/enable`, {}),

  /** 重算考勤。幂等：重复执行结果一致，HR 可放心多次点击。 */
  recalculate: (body: { start_date: string; end_date: string; employee_ids?: number[] }) =>
    api.post<{
      computed_days: number
      start_date: string
      end_date: string
      message: string
      skipped_locked_employees?: {
        employee_id: number
        employee_no: string
        employee_name: string
        locked_periods: { start_date: string; end_date: string; reason: string }[]
      }[]
    }>('/v1/attendance/calculate', body),

  listDaily: (params: {
    start_date: string
    end_date: string
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.get<{ total: number; items: DailyAttendance[] }>(
      `/v1/attendance/daily?${qs.toString()}`,
    )
  },

  importBatches: (limit = 20) =>
    api.get<
      {
        batch_no: string
        source_system: string
        status: string
        total_rows: number
        success_rows: number
        duplicate_rows: number
        failed_rows: number
        created_at: string | null
      }[]
    >(`/v1/attendance/import/batches?limit=${limit}`),
}
