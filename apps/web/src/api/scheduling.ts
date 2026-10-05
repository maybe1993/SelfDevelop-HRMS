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

export const schedulingApi = {
  listShifts: () => api.get<Shift[]>('/v1/attendance/shifts'),

  createShift: (body: {
    code: string
    name: string
    start_minute: number
    end_minute: number
    break_start_minute?: number | null
    break_end_minute?: number | null
    late_tolerance_minutes?: number
    early_tolerance_minutes?: number
  }) => api.post<Shift>('/v1/attendance/shifts', body),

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
