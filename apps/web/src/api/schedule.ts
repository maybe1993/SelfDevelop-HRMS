import type { LeaveProof } from './leave-proofs'
/**
 * 考勤排班/节假日/请假 API 客户端（W10 制造业考勤）。
 * 字段与后端 attendance_schedule.py 一致。
 */
import { api } from './client'
import { loadRosterEmployees } from './employeeCandidates'

export interface ScheduleItem {
  employee_id: number
  employee_name?: string | null
  employee_choice_shift_ids?: number[]
  work_date: string
  shift_id: number
  shift_code: string | null
  shift_name: string | null
  source: string
  schedule_change_approval_required?: boolean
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
  proof?: LeaveProof | null
  id: number
  employee_id: number
  employee_name: string | null
  leave_type: string
  leave_type_label: string
  start_minute?: number | null
  end_minute?: number | null
  start_date: string
  end_date: string
  leave_days: number
  reason: string | null
  status: string
  allowed_actions?: ('approved' | 'rejected' | 'cancelled')[]
  requires_new_request?: boolean
}

export interface EmployeeLite { id: number; employee_no: string; name: string }

export interface GroupScheduleSelection { employee_ids: number[]; start_date: string; end_date: string }

export interface GroupSchedulePreview {
  count: number
  can_confirm: boolean
  digest: string
  rows: {
    employee_id: number
    employee_name: string
    group_name: string | null
    shift_name: string | null
    dates: string[]
    statuses: {
      date: string
      scheduled: boolean
      locked: boolean
      pending_approval: boolean
      approval_required: boolean
      outside_employment: boolean
    }[]
    issue: string | null
  }[]
}

export interface ScheduleChangeBody {
  employee_id: number; work_date: string; expected_shift_id: number
  new_shift_id: number; reason: string; request_id: string
}

type ScheduleChangeResult = { instance_id: number; status: string; message: string }

export const scheduleApi = {
  exportMonth: (month: string) => api.download('/v1/attendance/schedule/export?' + new URLSearchParams({ month })),
  listSchedule: (params: { start_date: string; end_date: string; employee_id?: number }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.get<{ items: ScheduleItem[]; borrowed_employees?: EmployeeLite[] }>(`/v1/attendance/schedule?${qs}`)
  },
  assign: (items: { employee_id: number; work_date: string; shift_id: number }[]) =>
    api.post<{ count: number; message: string }>('/v1/attendance/schedule/assign', { items }),
  previewGroupDefaults: (selection: GroupScheduleSelection) =>
    api.post<GroupSchedulePreview>('/v1/attendance/schedule/group-defaults/preview', selection),
  confirmGroupDefaults: (selection: GroupScheduleSelection, expected_digest: string) =>
    api.post<{ count: number; message: string }>('/v1/attendance/schedule/group-defaults/confirm',
      { ...selection, expected_digest }),
  requestChange: (body: ScheduleChangeBody) => api.post<ScheduleChangeResult>('/v1/attendance/schedule/change-requests', body),
  ownSecondmentSchedule: (period: string) => api.get<{ rows: ScheduleItem[]; shifts: ShiftOption[] }>(
    `/v1/my/attendance/secondment-schedule?${new URLSearchParams({ period })}`),
  requestOwnSecondmentChange: (body: ScheduleChangeBody) => {
    const { work_date, expected_shift_id, new_shift_id, reason, request_id } = body
    return api.post<ScheduleChangeResult>('/v1/my/attendance/secondment-schedule/change-requests',
      { work_date, expected_shift_id, new_shift_id, reason, request_id })
  },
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
  leaveOptions: (employeeId: number) =>
    api.get<{ items: { key: string; name: string; require_proof?: boolean }[] }>(`/v1/attendance/leaves/options?employee_id=${employeeId}`),
  createLeave: (body: {
    employee_id: number; leave_type: string
    start_date: string; end_date: string
    start_minute: number; end_minute: number; calculate_from_times: true; proof_id?: string; reason?: string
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

export const LEAVE_STATUS_META: Record<string, { text: string; color: string }> = {
  pending: { text: '待审批', color: 'blue' },
  approved: { text: '已批准', color: 'green' },
  rejected: { text: '已驳回', color: 'red' },
  cancelled: { text: '已撤销', color: 'default' },
}
