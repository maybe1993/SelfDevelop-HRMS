/**
 * 考勤排班/节假日/请假 API 客户端（W10 制造业考勤）。
 * 字段与后端 attendance_schedule.py 一致。
 */
import { api } from './client'
import { loadRosterEmployees } from './employeeCandidates'

export interface ScheduleItem {
  employee_id: number
  work_date: string
  shift_id: number
  shift_code: string | null
  shift_name: string | null
  source: string
}

export interface ShiftOption {
  id: number
  code: string
  name: string
  standard_minutes: number
  crosses_midnight: boolean
}

export interface HolidayItem {
  id: number
  holiday_date: string
  kind: 'holiday' | 'workday'
  name: string | null
  year: number
}

export interface LeaveItem {
  id: number
  employee_id: number
  employee_name: string | null
  leave_type: string
  leave_type_label: string
  start_date: string
  end_date: string
  leave_days: number
  reason: string | null
  status: string
  allowed_actions?: ('approved' | 'rejected' | 'cancelled')[]
  requires_new_request?: boolean
}

export interface EmployeeLite { id: number; employee_no: string; name: string }

export const scheduleApi = {
  listSchedule: (params: { start_date: string; end_date: string; employee_id?: number }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.get<{ items: ScheduleItem[] }>(`/v1/attendance/schedule?${qs}`)
  },
  assign: (items: { employee_id: number; work_date: string; shift_id: number }[]) =>
    api.post<{ count: number; message: string }>('/v1/attendance/schedule/assign', { items }),
  cycle: (body: {
    employee_ids: number[]
    anchor_date: string
    end_date: string
    pattern: (number | null)[]
  }) => api.post<{ count: number; message: string }>('/v1/attendance/schedule/cycle', body),
  clear: (params: { start_date: string; end_date: string; employee_id?: number }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.delete<{ deleted: number; message: string }>(`/v1/attendance/schedule?${qs}`)
  },
  holidays: (year: number) =>
    api.get<HolidayItem[]>(`/v1/attendance/holidays?year=${year}`),
  upsertHolidays: (items: {
    holiday_date: string; kind: 'holiday' | 'workday'; name?: string
  }[]) =>
    api.post<{ count: number; message: string }>('/v1/attendance/holidays', { items }),
  leaves: (params: {
    start_date?: string; end_date?: string; employee_id?: number
    status?: string; page?: number; page_size?: number
  }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.get<{ total: number; items: LeaveItem[] }>(`/v1/attendance/leaves?${qs}`)
  },
  createLeave: (body: {
    employee_id: number; leave_type: string
    start_date: string; end_date: string
    leave_days: number; reason?: string
  }) => api.post<{ id: number; message: string }>('/v1/attendance/leaves', body),
  setLeaveStatus: (id: number, status: 'approved' | 'rejected' | 'cancelled') =>
    api.patch<{ id: number; status: string; message: string }>(
      `/v1/attendance/leaves/${id}`, { status },
    ),
  shifts: () => api.get<ShiftOption[]>('/v1/attendance/shifts'),
  employees: async (): Promise<{ total: number; items: EmployeeLite[] }> => {
    const items = await loadRosterEmployees()
    return { total: items.length, items }
  },
}

export const LEAVE_TYPE_OPTIONS = [
  { value: 'sick', label: '病假' },
  { value: 'personal', label: '事假' },
  { value: 'annual', label: '年假' },
  { value: 'marriage', label: '婚假' },
  { value: 'maternity', label: '产假' },
  { value: 'paternity', label: '陪产假' },
  { value: 'bereavement', label: '丧假' },
  { value: 'injury', label: '工伤假' },
]

export const LEAVE_STATUS_META: Record<string, { text: string; color: string }> = {
  pending: { text: '待审批', color: 'blue' },
  approved: { text: '已批准', color: 'green' },
  rejected: { text: '已驳回', color: 'red' },
  cancelled: { text: '已撤销', color: 'default' },
}
