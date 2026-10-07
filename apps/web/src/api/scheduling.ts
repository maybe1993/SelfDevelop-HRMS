/**
 * 排班与日考勤 API 客户端。
 *
 * 字段名与后端 ShiftOut / DailyOut 保持一致（apps/api/app/api/scheduling.py）。
 */
import { api } from './client'

export interface Shift {
  id: number
  code: string
  name: string
  /** 相对 00:00 的分钟数；>1440 表示跨日 */
  start_minute: number
  end_minute: number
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
  /** W11 多班段：[{start:"09:00",end:"12:00",kind:"work|rest",punch:"required|optional"}] */
  segments?: { start: string; end: string; kind: string; punch?: string }[] | null
  remark?: string | null
}

/** W11：员工假期类型配置 */
export interface LeaveTypeConfig {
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
  remark: string | null
  status: string
}

export interface DailyAttendance {
  id: number
  employee_id: number
  work_date: string
  standard_minutes: number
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
export interface RecordRow {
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
export interface RecordDetail {
  record: RecordRow & { shift_name: string | null }
  punches: {
    id: number
    punch_type: string
    time: string
    source_system: string
    manually_corrected: boolean
    remark: string | null
  }[]
  leaves: {
    id: number
    leave_type: string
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
}

interface ShiftWriteBody {
  code: string
  name: string
  start_minute: number
  end_minute: number
  break_start_minute?: number | null
  break_end_minute?: number | null
  late_tolerance_minutes?: number
  early_tolerance_minutes?: number
  shift_kind?: string
  flexible_minutes?: number
  segments?: { start: string; end: string; kind: string; punch?: string }[] | null
}

interface LeaveTypeWriteBody {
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
  remark?: string
}

export const schedulingApi = {
  listShifts: () => api.get<Shift[]>('/v1/attendance/shifts'),

  createShift: (body: ShiftWriteBody) => api.post<Shift>('/v1/attendance/shifts', body),

  /** W11：修改班次 */
  updateShift: (shiftId: number, body: ShiftWriteBody) =>
    api.put<Shift>(`/v1/attendance/shifts/${shiftId}`, body),

  /** W11：停用班次 */
  deleteShift: (shiftId: number) =>
    api.delete<{ message: string }>(`/v1/attendance/shifts/${shiftId}`),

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
    api.get<SpecialRecordRow[]>(`/v1/attendance/special-records?${qs}`),

  /** 日报行详情（打卡/请假/专项明细聚合） */
  recordDetail: (recordId: number) =>
    api.get<RecordDetail>(`/v1/attendance/records/${recordId}/detail`),

  /** 重算考勤。幂等：重复执行结果一致，HR 可放心多次点击。 */
  recalculate: (body: { start_date: string; end_date: string; employee_ids?: number[] }) =>
    api.post<{
      computed_days: number
      start_date: string
      end_date: string
      message: string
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
