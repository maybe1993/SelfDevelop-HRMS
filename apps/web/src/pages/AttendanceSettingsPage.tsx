import { AttendancePeriodReviewPanel } from '../components/AttendancePeriodReviewPanel'
import { AttendancePunchTolerancePanel } from '../components/AttendancePunchTolerancePanel'
import { ComprehensiveHoursPreview } from '../components/ComprehensiveHoursPreview'
import { useCurrentPage } from '../utils/use-current-page'
import { PayrollAttendancePeriods, READ_PAY_PERIOD, WRITE_PAY_PERIOD } from '../components/PayrollAttendancePeriods'
import { accessSignature, canAccess } from '../utils/role-access'
import { CompanyAttendanceNotice } from '../components/CompanyAttendanceScope'
import { AttendanceAccessProvider, AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from '../components/AttendanceAccess'
import type { CurrentUser } from '../api/client'
import { ExemptExecutionPanel } from '../components/ExemptExecutionPanel'
import { PublicAttendancePanel } from '../components/PublicAttendancePanel'
import { ExemptFullPreviewPanel } from '../components/ExemptFullPreviewPanel'
import { ExemptReviewVersionsPanel } from '../components/ExemptReviewVersionsPanel'
import { OvertimeCapVersionPanel } from '../components/OvertimeCapVersionPanel'
import { OvertimeCapPreviewPanel } from '../components/OvertimeCapPreviewPanel'
import { PublicOutingPreviewPanel } from '../components/PublicOutingPreviewPanel'
import { TripExecutionPanel } from '../components/TripExecutionPanel'
import { OutingExecutionPanel } from '../components/OutingExecutionPanel'
import { OutingPunchOverlapPanel } from '../components/OutingPunchOverlapPanel'
import { PublicOutingRuleVersionsPanel } from '../components/PublicOutingRuleVersionsPanel'
import { ScheduleCalendarVersionPanel } from '../components/ScheduleCalendarVersionPanel'
import { SchedulePeriodVersionPanel } from '../components/SchedulePeriodVersionPanel'
import { ScheduleWeekVersionPanel } from '../components/ScheduleWeekVersionPanel'
import { ScheduleChangeVersionPanel } from '../components/ScheduleChangeVersionPanel'
import { ScheduleEditWindowPanel } from '../components/ScheduleEditWindowPanel'
import { ScheduleOverlapPanel, SCHEDULE_OVERLAP_HINT } from '../components/ScheduleOverlapPanel'
import { AttendanceLocksPanel } from '../components/AttendanceLocksPanel'
import { DayOwnershipPanel } from '../components/DayOwnershipPanel'
/**
 * 考勤设置页（W16 完整版：复刻 iHR360「考勤设置」——8 组配置全部可新建/编辑/启停）。
 *
 * W15 的问题（用户反馈①）：只有新建没有编辑、排班分组连新建都没有、
 * 大量字段（经纬度/归属日/锁定限制/提醒方式/补卡归属/适用范围）没暴露。
 *
 * 后端契约：/v1/attendance/settings/*（attendance_settings.py）。
 */
import { AttendanceCapabilityNotice } from '../components/AttendanceCapabilityNotice'
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, Form, Input, InputNumber, Select, Space, Switch,
  Table, Tabs, Tag, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '../api/client'
import { GroupTimezoneEffective } from '../components/GroupTimezoneEffective'
import { GroupTimezoneSelect } from '../components/GroupTimezoneSelect'
import { attendanceOptionsApi } from '../api/attendanceOptions'
import { loadEmployeeCandidates } from '../api/employeeCandidates'
import { schedulingApi } from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'


/* ---------------- 类型 ---------------- */

interface WorkCalendarRow {
  id: number; name: string; rest_kind: string
  rest_weekdays: string | null; rest_month_days: string | null
  sync_legal_holiday: boolean; holiday_region: string | null
  rest_shift_id: number | null
  special_dates: { date: string; to_rest: boolean }[] | null
  is_default: boolean
}
interface PunchMethodRow {
  id: number; name: string; kind: string
  latitude: number | null; longitude: number | null
  radius_meters: number | null; wifi_name: string | null; wifi_mac: string | null
  wifi_entries: { name: string; mac: string }[] | null
  photo_required: boolean
  is_default: boolean; enabled: boolean
}
interface GroupRow {
  id: number; name: string; calendar_id: number | null
  shift_ids: number[] | null; default_shift_id: number | null
  auto_default_shift_id: number | null
  employee_can_choose_shift: boolean; multi_shift_per_day: boolean
  photo_required: boolean; outside_policy: string
  outside_photo: boolean; outside_face: boolean; timezone: string
  punch_method_ids: number[] | null; specialist_user_id: number | null
  specialist_name?: string | null
  scope_type: string; scope_relation: string; position_ids: number[] | null
  scope_values: number[] | null; status: string
}
interface MakeupRuleRow {
  id: number; name: string; is_default: boolean; allow_makeup: boolean; allow_both_punches: boolean; allow_punch_correction: boolean
  require_reason: boolean; reasons: string[] | null; belong_mode: string
  monthly_limit: number; monthly_limit_start_day: number | null
  daily_limit: number; defer_days_limit: number
  deadline_mode: string; next_month_deadline_day: number | null
  allowed_types: string | null; hint_mode: string; hint_recent_days: number | null
  work_time_only: boolean; scope_type: string; scope_values: number[] | null
  status: string
}
interface PeriodRow {
  id: number; name: string; start_day: number; end_day: number
  cross_month: boolean; lock_mode: string; auto_lock_days: number | null
  require_confirm: boolean; notify_employee: boolean; pending_doc_action: string
  lock_restrict: boolean; locked_types: string | null
  exclude_employee_ids: number[] | null
  scope_type: string; scope_values: number[] | null
  is_default: boolean; locked: boolean; status: string
}
interface AlertRuleRow {
  id: number; target: string; alert_type: string; alert_time: string | null
  cycle: string; weekdays: string | null
  month_day?: number | null; scope: string; channels: string; enabled: boolean
}
interface ComplianceRow {
  id: number; name: string; edit_window: string; edit_window_days: number | null
  weekly_warn_hours: number | null; period_warn_hours: number | null
  ot_block_hours: number | null
  no_overlap_consecutive_days: boolean; rest_day_no_rest_shift: boolean
  holiday_no_rest_shift: boolean; ot_day_rest_only: boolean
  approval_enabled: boolean
  notify_employee: boolean; notify_specialist: boolean
  scope_type: string; scope_values: number[] | null; status: string
}
interface ExemptRow {
  id: number; target_type: string; target_id: number
  target_name: string | null; reason: string | null
}
interface ComprehensiveHoursRow {
  id: number; name: string; scope_type: string; scope_relation: string
  scope_values: number[] | null; status: string
  cycle_months: number; standard_hours_mode: string; standard_hours: number | null
  effective_month: string | null; settle_mode: string; settle_n: number | null
  overtime_out_mode: string; split_salary_hours: number | null
  split_comp_hours: number | null; day_hours_ratio: number | null
  under_hours_mode: string; defer_max_hours: number | null
  holiday_hours_mode: string
}
interface OutingRuleRow {
  id: number; name: string; kind: string; scope_type: string
  scope_values: number[] | null; status: string
  min_minutes: number | null; step_minutes: number | null; max_minutes: number | null
  punch_required: boolean; count_rest_days: boolean
}

interface ShiftOption { id: number; name: string }
interface UserOption { user_id: number; name: string }

/* ---------------- 常量 ---------------- */

const REST_KIND: Record<string, string> = { weekly: '按周休息', monthly: '按月休息', none: '无固定休息日' }
const PUNCH_KIND: Record<string, string> = { location: '地点核对资料', wifi: '办公网络核对资料', machine: '考勤机资料', self: '自主签到资料' }
const WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const ALERT_TARGET: Record<string, string> = {
  employee: '员工本人', mgr_leader: '直属领导', dept_leader: '部门负责人', schedule_specialist: '排班专员',
}
const ALERT_SCOPE: Record<string, string> = {
  this_week: '本周', last_week: '上周', last_workday: '上一工作日',
  this_month: '本月', last_month: '上月',
}
const EDIT_WINDOW: Record<string, string> = {
  last_month: '仅可修改上月及以后的排班',
  this_month: '仅可修改本月及以后的排班',
  next_n_days: '按提前天数限制排班修改',
  day_of_month: '每月设一天作为上月排班修改截止日',
}
const SCOPE_LABEL: Record<string, string> = {
  employee: '指定员工', position: '指定职位', department: '按部门', all: '全体', employee_type: '按员工类型',
}

function groupSelectedLabel(fallback: string) {
  return ({ label }: { label?: React.ReactNode }) => typeof label === 'string' && label.trim() ? label : fallback
}

const settingsApi = {
  calendars: () => api.get<WorkCalendarRow[]>('/v1/attendance/settings/calendars'),
  createCalendar: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/calendars', body),
  updateCalendar: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/calendars/${id}`, body),
  punchMethods: () => api.get<PunchMethodRow[]>('/v1/attendance/settings/punch-methods'),
  createPunchMethod: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/punch-methods', body),
  updatePunchMethod: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/punch-methods/${id}`, body),
  groups: () => api.get<GroupRow[]>('/v1/attendance/settings/groups'),
  createGroup: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/groups', body),
  updateGroup: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/groups/${id}`, body),
  makeupRules: () => api.get<MakeupRuleRow[]>('/v1/attendance/settings/makeup-rules'),
  createMakeupRule: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/makeup-rules', body),
  updateMakeupRule: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/makeup-rules/${id}`, body),
  periods: () => api.get<PeriodRow[]>('/v1/attendance/settings/periods'),
  createPeriod: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/periods', body),
  updatePeriod: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/periods/${id}`, body),
  alertRules: () => api.get<AlertRuleRow[]>('/v1/attendance/settings/alert-rules'),
  createAlertRule: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/alert-rules', body),
  updateAlertRule: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/alert-rules/${id}`, body),
  compliances: () => api.get<ComplianceRow[]>('/v1/attendance/settings/compliances'),
  createCompliance: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/compliances', body),
  updateCompliance: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/compliances/${id}`, body),
  exempts: () => api.get<ExemptRow[]>('/v1/attendance/settings/exempts'),
  createExempt: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/exempts', body),
  deleteExempt: (id: number) => api.delete<{ message: string }>(`/v1/attendance/settings/exempts/${id}`),
  comprehensiveHours: () => api.get<ComprehensiveHoursRow[]>('/v1/attendance/settings/comprehensive-hours'),
  createComprehensiveHours: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/comprehensive-hours', body),
  updateComprehensiveHours: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/comprehensive-hours/${id}`, body),
  outingRules: () => api.get<OutingRuleRow[]>('/v1/attendance/settings/outing-rules'),
  createOutingRule: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/outing-rules', body),
  updateOutingRule: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/outing-rules/${id}`, body),
  lockPeriod: (id: number) => api.post<{ id: number; message: string }>(`/v1/attendance/settings/periods/${id}/lock`, {}),
  unlockPeriod: (id: number) => api.post<{ id: number; message: string }>(`/v1/attendance/settings/periods/${id}/unlock`, {}),
  specialistCandidates: () => api.get<UserOption[]>('/v1/attendance/settings/specialist-candidates'),
}

/* ---------------- 页面 ---------------- */

export default function AttendanceSettingsPage({ user }: { user?: CurrentUser | null }) {
  const canRead = canAccess(user, READ_PAY_PERIOD)
  const canWrite = canAccess(user, WRITE_PAY_PERIOD)
  const canReadAttendance = canAccess(user, 'attendance:read')
  const payrollPeriods = (canRead || canWrite)
    ? <PayrollAttendancePeriods key={accessSignature(user)} canRead={canRead} canWrite={canWrite} /> : null
  if (payrollPeriods && !canReadAttendance) {
    return <div style={{ padding: 24 }}><PageHeader title="考勤设置" />{payrollPeriods}</div>
  }
  return <AttendanceAccessProvider user={user}><AttendanceSettingsPageContent payrollPeriods={payrollPeriods} canReadAttendance={canReadAttendance} canChooseSalaryMonth={canAccess(user, 'payroll:calculate')} /></AttendanceAccessProvider>
}

function AttendanceSettingsPageContent({ payrollPeriods, canReadAttendance, canChooseSalaryMonth }: { payrollPeriods: React.ReactNode; canReadAttendance: boolean; canChooseSalaryMonth: boolean }) {
  const isCurrentPage = useCurrentPage()
  const { message: toast } = App.useApp()
  const attendanceAccess = useAttendanceAccess()
  const companyScope = attendanceAccess.can('companyWrite')
  const [activeCapability, setActiveCapability] = useState('calendar')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)

  const [calendars, setCalendars] = useState<WorkCalendarRow[]>([])
  const [punchMethods, setPunchMethods] = useState<PunchMethodRow[]>([])
  const [groups, setGroups] = useState<GroupRow[]>([])
  const [makeupRules, setMakeupRules] = useState<MakeupRuleRow[]>([])
  const [periods, setPeriods] = useState<PeriodRow[]>([])
  const [alertRules, setAlertRules] = useState<AlertRuleRow[]>([])
  const [compliances, setCompliances] = useState<ComplianceRow[]>([])
  const [exempts, setExempts] = useState<ExemptRow[]>([])
  const [comprehensiveHours, setComprehensiveHours] = useState<ComprehensiveHoursRow[]>([])
  const [outingRules, setOutingRules] = useState<OutingRuleRow[]>([])

  // 下拉候选：班次 / 排班专员
  const [shifts, setShifts] = useState<ShiftOption[]>([])
  const [specialists, setSpecialists] = useState<UserOption[]>([])
  const [departments, setDepartments] = useState<{ id: number; name: string }[]>([])
  const [employees, setEmployees] = useState<{ id: number; name: string }[]>([])
  const [employeeCandidatesState, setEmployeeCandidatesState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [employeeCandidatesAttempt, setEmployeeCandidatesAttempt] = useState(0)
  const [positions, setPositions] = useState<{ id: number; name: string }[]>([])

  // Modal：type + editingId（null = 新建）
  const [modalType, setModalType] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [c, p, g, m, pd, ar, cp, ex, ch, or_] = await Promise.all([
        settingsApi.calendars(), settingsApi.punchMethods(), settingsApi.groups(),
        settingsApi.makeupRules(), settingsApi.periods(), settingsApi.alertRules(),
        settingsApi.compliances(), settingsApi.exempts(),
        settingsApi.comprehensiveHours(), settingsApi.outingRules(),
      ])
      setCalendars(c); setPunchMethods(p); setGroups(g); setMakeupRules(m)
      setPeriods(pd); setAlertRules(ar); setCompliances(cp); setExempts(ex)
      setComprehensiveHours(ch); setOutingRules(or_)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  // 员工名单完整读取后再提供候选；失败或切换页面时不留下部分名单。
  useEffect(() => {
    let active = true
    setEmployees([])
    setEmployeeCandidatesState('loading')
    void loadEmployeeCandidates().then(items => {
      if (active) {
        setEmployees(items)
        setEmployeeCandidatesState('ready')
      }
    }).catch(() => {
      if (active) setEmployeeCandidatesState('error')
    })
    return () => { active = false }
  }, [employeeCandidatesAttempt])

  // 其他下拉候选加载（失败不阻塞页面）
  useEffect(() => {
    void (async () => {
      try {
        const [sh, choices, sp] = await Promise.all([
          schedulingApi.listShifts(),
          attendanceOptionsApi.load(),
          settingsApi.specialistCandidates(),
        ])
        setShifts(sh.map((s) => ({ id: s.id, name: s.name })))
        setDepartments(choices.departments)
        setSpecialists(sp)
        setPositions(choices.positions)
      } catch { /* 候选失败不阻塞 */ }
    })()
  }, [])

  const openCreate = (type: string) => {
    form.resetFields()
    setEditingId(null)
    // 预置默认值（与 W15 行为一致）
    const defaults: Record<string, object> = {
      calendar: { rest_kind: 'weekly', rest_weekdays: ['5', '6'], sync_legal_holiday: true },
      punch: { kind: 'location', radius_meters: 200, enabled: true },
      group: { scope_type: 'department', status: 'active', outside_policy: 'outing', timezone: 'UTC+8', scope_relation: 'or' },
      makeup: { belong_mode: 'schedule_day', monthly_limit: 3, defer_days_limit: 7, allow_makeup: true, scope_type: 'department', deadline_mode: 'natural_days', hint_mode: 'none' },
      period: { start_day: 1, end_day: 31, lock_mode: 'manual', scope_type: companyScope ? 'all' : 'department', pending_doc_action: 'keep' },
      alert: { target: 'employee', alert_type: 'attendance', cycle: 'week', weekdays: ['1', '5'], scope: 'this_week', channels: 'app', enabled: true },
      compliance: { edit_window: 'this_month', scope_type: companyScope ? 'all' : 'department', notify_employee: true },
      exempt: { target_type: 'employee' },
      comprehensiveHours: { scope_type: 'position', scope_relation: 'or', cycle_months: 1, standard_hours_mode: 'fixed', settle_mode: 'current', overtime_out_mode: 'to_salary', under_hours_mode: 'ignore', holiday_hours_mode: 'natural_day', prorate_mode: 'natural_day' },
      outing: { kind: 'trip', scope_type: companyScope ? 'all' : 'department' },
    }
    if (defaults[type]) form.setFieldsValue(defaults[type])
    setModalType(type)
  }

  const openEdit = (type: string, row: Record<string, unknown>) => {
    form.resetFields()
    setEditingId(row.id as number)
    const v: Record<string, unknown> = { ...row }
    // 数组→表单格式转换
    if (type === 'calendar' && typeof row.rest_weekdays === 'string') {
      v.rest_weekdays = (row.rest_weekdays as string).split(',').filter(Boolean)
    }
    if (type === 'alert' && typeof row.weekdays === 'string' && row.cycle === 'week') {
      v.weekdays = (row.weekdays as string).split(',').filter(Boolean)
    }
    if (type === 'makeup' && row.reasons == null) v.reasons = undefined
    form.setFieldsValue(v)
    setModalType(type)
  }

  const closeModal = () => { form.resetFields(); setEditingId(null); setModalType(null) }

  const buildBody = (type: string, v: Record<string, unknown>): object => {
    switch (type) {
      case 'calendar':
        return {
          name: v.name, rest_kind: v.rest_kind,
          rest_weekdays: v.rest_kind === 'weekly'
            ? (v.rest_weekdays as string[] ?? []).join(',') : null,
          rest_month_days: v.rest_kind === 'monthly' ? v.rest_month_days ?? null : null,
          sync_legal_holiday: !!v.sync_legal_holiday,
          holiday_region: v.sync_legal_holiday ? (v.holiday_region ?? null) : null,
          rest_shift_id: v.rest_shift_id ?? null,
          is_default: !!v.is_default,
        }
      case 'punch':
        return {
          name: v.name, kind: v.kind,
          latitude: v.latitude ?? null, longitude: v.longitude ?? null,
          radius_meters: v.radius_meters ?? null,
          wifi_name: v.wifi_name ?? null, wifi_mac: v.wifi_mac ?? null,
          // 网页没有额外网络清单的编辑项，保存原方案时沿用已读到的清单。
          ...(editingId == null ? {} : { wifi_entries: form.getFieldValue('wifi_entries') }),
          photo_required: !!v.photo_required,
          is_default: !!v.is_default, enabled: v.enabled !== false,
        }
      case 'group':
        return {
          name: v.name, calendar_id: v.calendar_id ?? null,
          shift_ids: ((v.shift_ids as number[] | null) ?? []).length ? v.shift_ids : null,
          default_shift_id: v.default_shift_id ?? null,
          auto_default_shift_id: v.auto_default_shift_id ?? null,
          employee_can_choose_shift: !!v.employee_can_choose_shift,
          multi_shift_per_day: !!v.multi_shift_per_day,
          photo_required: !!v.photo_required,
          outside_policy: v.outside_policy ?? 'outing',
          outside_photo: !!v.outside_photo,
          outside_face: !!v.outside_face,
          timezone: v.timezone ?? 'UTC+8',
          punch_method_ids: ((v.punch_method_ids as number[] | null) ?? []).length ? v.punch_method_ids : null,
          specialist_user_id: v.specialist_user_id ?? null,
          scope_type: v.scope_type ?? 'department',
          scope_relation: v.scope_relation ?? form.getFieldValue('scope_relation') ?? 'or',
          position_ids: form.getFieldValue('position_ids') ?? null,
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
        }
      case 'makeup':
        return {
          name: v.name, is_default: !!v.is_default,
          allow_makeup: v.allow_makeup !== false,
          allow_both_punches: !!v.allow_both_punches,
          allow_punch_correction: !!v.allow_punch_correction,
          require_reason: !!v.require_reason,
          reasons: v.reasons
            ? String(v.reasons).split(/[,，]/).map((s) => s.trim()).filter(Boolean) : null,
          belong_mode: v.belong_mode ?? 'schedule_day',
          monthly_limit: v.monthly_limit ?? 0,
          monthly_limit_start_day: Number(v.monthly_limit) > 0 ? (v.monthly_limit_start_day ?? null) : null,
          daily_limit: v.daily_limit ?? 0,
          deadline_mode: v.deadline_mode ?? 'natural_days',
          next_month_deadline_day: v.deadline_mode === 'next_month_n_day'
            ? (v.next_month_deadline_day ?? null) : null,
          defer_days_limit: v.deadline_mode === 'natural_days' ? (v.defer_days_limit ?? 0) : 0,
          allowed_types: v.allowed_types
            ? String(v.allowed_types).split(/[,，]/).map((s) => s.trim()).filter(Boolean).join(',') : null,
          hint_mode: v.hint_mode ?? 'none',
          hint_recent_days: v.hint_mode === 'recent_days' ? (v.hint_recent_days ?? null) : null,
          work_time_only: !!v.work_time_only,
          scope_type: v.scope_type ?? 'department',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
        }
      case 'period':
        return {
          name: v.name, start_day: v.start_day, end_day: v.end_day,
          cross_month: Number(v.end_day) > 31,
          lock_mode: v.lock_mode ?? 'manual',
          auto_lock_days: v.lock_mode === 'auto' ? (v.auto_lock_days ?? null) : null,
          require_confirm: !!v.require_confirm,
          notify_employee: !!v.notify_employee,
          pending_doc_action: v.pending_doc_action ?? 'keep',
          lock_restrict: !!v.lock_restrict,
          locked_types: v.lock_restrict ? (v.locked_types ?? null) : null,
          exclude_employee_ids: form.getFieldValue('exclude_employee_ids') ?? null,
          scope_type: v.scope_type ?? 'all',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
          is_default: !!v.is_default,
        }
      case 'alert':
        return {
          target: v.target,
          alert_type: v.alert_type ?? 'attendance',
          alert_time: v.alert_time ?? null,
          cycle: v.cycle,
          weekdays: v.cycle === 'week' ? (v.weekdays as string[] ?? []).join(',') : null,
          month_day: v.cycle === 'month' ? (v.month_day ?? null) : null,
          scope: v.scope,
          channels: v.channels ?? 'app', enabled: v.enabled !== false,
        }
      case 'compliance':
        return {
          name: v.name, edit_window: v.edit_window,
          edit_window_days: v.edit_window === 'next_n_days' || v.edit_window === 'day_of_month'
            ? (v.edit_window_days ?? null) : null,
          weekly_warn_hours: v.weekly_warn_hours ?? null,
          period_warn_hours: v.period_warn_hours ?? null,
          ot_block_hours: v.ot_block_hours ?? null,
          no_overlap_consecutive_days: !!v.no_overlap_consecutive_days,
          rest_day_no_rest_shift: !!v.rest_day_no_rest_shift,
          holiday_no_rest_shift: !!v.holiday_no_rest_shift,
          ot_day_rest_only: !!v.ot_day_rest_only,
          approval_enabled: !!v.approval_enabled,
          notify_employee: !!v.notify_employee,
          notify_specialist: !!v.notify_specialist,
          scope_type: v.scope_type ?? 'all',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
        }
      case 'exempt':
        return {
          target_type: v.target_type, target_id: Number(v.target_id),
          reason: v.reason ?? null,
        }
      case 'comprehensiveHours':
        return {
          name: v.name, scope_type: v.scope_type ?? 'position',
          scope_relation: v.scope_relation ?? form.getFieldValue('scope_relation') ?? 'or',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
          cycle_months: v.cycle_months ?? 1,
          standard_hours_mode: v.standard_hours_mode ?? 'fixed',
          standard_hours: v.standard_hours ?? null,
          effective_month: v.effective_month ?? null,
          settle_mode: v.settle_mode ?? 'current',
          settle_n: v.settle_mode === 'before_n' ? (v.settle_n ?? null) : null,
          overtime_out_mode: v.overtime_out_mode ?? 'to_salary',
          split_salary_hours: v.overtime_out_mode === 'split' ? (v.split_salary_hours ?? null) : null,
          split_comp_hours: v.overtime_out_mode === 'split' ? (v.split_comp_hours ?? null) : null,
          day_hours_ratio: v.day_hours_ratio ?? null,
          under_hours_mode: v.under_hours_mode ?? 'ignore',
          defer_max_hours: v.under_hours_mode === 'defer' ? (v.defer_max_hours ?? null) : null,
          holiday_hours_mode: v.holiday_hours_mode ?? 'natural_day',
        }
      case 'outing':
        return {
          name: v.name, kind: v.kind,
          scope_type: v.scope_type ?? 'all',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
          min_minutes: v.min_minutes ?? null,
          step_minutes: v.step_minutes ?? null,
          max_minutes: v.max_minutes ?? null,
          punch_required: !!v.punch_required,
          count_rest_days: !!v.count_rest_days,
        }
      default:
        return {}
    }
  }

  const submit = async () => {
    if (!modalType) return
    try {
      const raw = await form.validateFields()
      if (!isCurrentPage()) return
      setSaving(true)
      const body = buildBody(modalType, raw)
      const pathMap: Record<string, string> = {
        calendar: 'calendars', punch: 'punch-methods', group: 'groups',
        makeup: 'makeup-rules', period: 'periods', alert: 'alert-rules',
        compliance: 'compliances', exempt: 'exempts',
        comprehensiveHours: 'comprehensive-hours', outing: 'outing-rules',
      }
      const base = `/v1/attendance/settings/${pathMap[modalType]}`
      const res = editingId != null
        ? await api.put<{ id: number; message: string }>(`${base}/${editingId}`, body)
        : await api.post<{ id: number; message: string }>(base, body)
      toast.success(res.message)
      closeModal()
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    } finally {
      setSaving(false)
    }
  }

  const removeExempt = (id: number) => {
    void settingsApi.deleteExempt(id).then(() => { toast.success('已移除'); return load() })
      .catch((e) => toast.error(e instanceof Error ? e.message : '操作失败'))
  }

  const togglePeriodLock = (row: PeriodRow) => {
    const call = row.locked ? settingsApi.unlockPeriod(row.id) : settingsApi.lockPeriod(row.id)
    void call.then((res) => { toast.success(res.message); return load() })
      .catch((e) => toast.error(e instanceof Error ? e.message : '操作失败'))
  }

  const editBtn = (type: string, row: Record<string, unknown>) => (
    <AttendanceWriteButton size="small" type="link" onClick={() => openEdit(type, row)}>编辑</AttendanceWriteButton>
  )

  /* ---- 列定义 ---- */

  const calCols: ColumnsType<WorkCalendarRow> = [
    { title: '日历名称', dataIndex: 'name', width: 160 },
    { title: '类型', dataIndex: 'rest_kind', width: 120,
      render: (v: string) => REST_KIND[v] ?? v },
    { title: '休息日', key: 'rest', width: 180,
      render: (_, r) => r.rest_kind === 'weekly'
        ? (r.rest_weekdays ?? '').split(',').filter(Boolean).map((d) => WEEKDAY_NAMES[Number(d)] ?? d).join('、') || '—'
        : r.rest_kind === 'monthly' ? `每月 ${r.rest_month_days ?? ''} 号` : '—' },
    { title: '记录节假日安排', dataIndex: 'sync_legal_holiday', width: 140,
      render: (v: boolean) => (v ? <Tag color="green">是</Tag> : <Tag>否</Tag>) },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('calendar', r as unknown as Record<string, unknown>) },
  ]

  const punchCols: ColumnsType<PunchMethodRow> = [
    { title: '方案名称', dataIndex: 'name', width: 160 },
    { title: '资料类型', dataIndex: 'kind', width: 140,
      render: (v: string) => PUNCH_KIND[v] ?? v },
    { title: '地点或办公网络资料', key: 'pos', width: 220,
      render: (_, r) => r.kind === 'location'
        ? `${r.latitude ?? '—'}, ${r.longitude ?? '—'}（半径 ${r.radius_meters ?? '—'} 米）`
        : r.kind === 'wifi' ? `${r.wifi_name ?? '—'} / ${r.wifi_mac ?? '—'}` : '—' },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '原方案状态', dataIndex: 'enabled', width: 100,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('punch', r as unknown as Record<string, unknown>) },
  ]

  const groupScopeChoices: Record<string, { id: number; name: string }[]> = { department: departments, position: positions, employee: employees }
  const groupCols: ColumnsType<GroupRow> = [
    { title: '分组名称', dataIndex: 'name', width: 160 },
    { title: '工作日历', dataIndex: 'calendar_id', width: 130,
      render: (v: number | null) => v == null ? '—' : calendars.find(c => c.id === v)?.name || '工作日历名称待核对' },
    { title: '默认班次', dataIndex: 'default_shift_id', width: 130,
      render: (v: number | null) => v == null ? '—' : shifts.find(s => s.id === v)?.name || '班次名称待核对' },
    { title: '原打卡方案', dataIndex: 'punch_method_ids', width: 160,
      render: (v: number[] | null) => v?.map(id => punchMethods.find(p => p.id === id)?.name || '打卡方案名称待核对').join('、') || '—' },
    { title: '排班专员', dataIndex: 'specialist_name', width: 110,
      render: (v: string | null | undefined, r) => v?.trim() || (r.specialist_user_id == null ? '未指定，由人事负责' : '排班专员姓名待核对') },
    { title: '适用范围', key: 'scope', width: 160,
      render: (_, r) => {
        const label = Object.hasOwn(SCOPE_LABEL, r.scope_type) ? SCOPE_LABEL[r.scope_type] : '适用范围待核对'
        const choices = Object.hasOwn(groupScopeChoices, r.scope_type) ? groupScopeChoices[r.scope_type] : []
        const names = r.scope_values?.map(id => choices.find(item => item.id === id)?.name || '名称待核对').join('、')
        return names ? `${label}：${names}` : label
      } },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('group', r as unknown as Record<string, unknown>) },
  ]

  const makeupCols: ColumnsType<MakeupRuleRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">其他情况</Tag> : '') },
    { title: '补卡归属', dataIndex: 'belong_mode', width: 110,
      render: (v: string) => ({ schedule_day: '排班日', natural_day: '自然日' }[v] ?? v) },
    { title: '原因必填', dataIndex: 'require_reason', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">是</Tag> : <Tag>否</Tag>) },
    { title: '补卡原因', dataIndex: 'reasons', width: 200,
      render: (v: string[] | null) => (v && v.length > 0 ? v.join('、') : '—') },
    { title: '每月限', dataIndex: 'monthly_limit', width: 80, align: 'right',
      render: (v: number) => (v ? `${v} 次` : '不限') },
    { title: '每日限', dataIndex: 'daily_limit', width: 80, align: 'right',
      render: (v: number) => (v ? `${v} 次` : '不限') },
    { title: '补请限', dataIndex: 'defer_days_limit', width: 90, align: 'right',
      render: (v: number) => (v ? `${v} 天内` : '不限') },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('makeup', r as unknown as Record<string, unknown>) },
  ]

  const periodCols: ColumnsType<PeriodRow> = [
    { title: '周期名称', dataIndex: 'name', width: 150 },
    { title: '起止', key: 'range', width: 160,
      render: (_, r) => `每月${r.start_day}号 至 ${r.end_day > 31 ? `次月${r.end_day - 31}号` : `${r.end_day}号`}` },
    { title: '锁定方式设置', dataIndex: 'lock_mode', width: 150,
      render: (v: string, r) => (v === 'auto'
        ? <Tag color="orange">自动锁定（仅保存）{r.auto_lock_days ? ` ${r.auto_lock_days}天` : ''}</Tag>
        : <Tag>手动锁定</Tag>) },
    { title: '员工确认设置', dataIndex: 'require_confirm', width: 120,
      render: (v: boolean) => (v ? <Tag>需要（仅保存）</Tag> : <Tag>不需要</Tag>) },
    { title: '计划限制', dataIndex: 'lock_restrict', width: 100,
      render: (v: boolean, r) => (v
        ? <Tag color="red">禁{r.locked_types ?? '全部'}</Tag> : '—') },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '操作', key: 'act', width: 140,
      render: (_, r) => (
        <Space size={0}>
          {editBtn('period', r as unknown as Record<string, unknown>)}
          <AttendanceWriteButton size="small" type="link" onClick={() => togglePeriodLock(r)}>
            {r.locked ? '清除锁定标记' : '保存锁定标记'}
          </AttendanceWriteButton>
        </Space>
      ) },
  ]

  const alertCols: ColumnsType<AlertRuleRow> = [
    { title: '提醒对象', dataIndex: 'target', width: 120,
      render: (v: string) => ALERT_TARGET[v] ?? v },
    { title: '提醒类型', dataIndex: 'alert_type', width: 100,
      render: (v: string) => ({ attendance: '出勤异常', missed_punch: '漏卡', schedule_forget: '排班遗忘' }[v] ?? v) },
    { title: '设定时间', dataIndex: 'alert_time', width: 90,
      render: (v: string | null) => v ?? '未填写' },
    { title: '周期', dataIndex: 'cycle', width: 80,
      render: (v: string) => ({ day: '按日', week: '按周', month: '按月' }[v] ?? v) },
    { title: '提醒日', key: 'days', width: 140,
      render: (_, r) => r.cycle === 'week'
        ? (r.weekdays ?? '').split(',').filter(Boolean).map((d) => WEEKDAY_NAMES[Number(d)] ?? d).join('、')
        : r.cycle === 'month' ? `每月 ${r.weekdays ?? r.month_day} 号` : '每天' },
    { title: '提醒范围', dataIndex: 'scope', width: 120,
      render: (v: string) => ALERT_SCOPE[v] ?? v },
    { title: '提醒方式', dataIndex: 'channels', width: 100,
      render: (v: string) => (v === 'app,email' ? '站内+邮件' : v === 'email' ? '邮件' : '站内') },
    { title: '状态设置', dataIndex: 'enabled', width: 110,
      render: (v: boolean) => (v ? <Tag>启用（仅保存）</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('alert', r as unknown as Record<string, unknown>) },
  ]

  const compCols: ColumnsType<ComplianceRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '排班修改窗口', dataIndex: 'edit_window', width: 190,
      render: (v: string, r) => {
        const days = r.edit_window_days
        if (v === 'next_n_days') {
          if (days == null) return '请编辑规则并填写提前天数。'
          return days === 0 ? '可修改今天及以后的排班' : `可修改从今天往后推 ${days} 天起的排班`
        }
        if (v === 'day_of_month') {
          return days == null ? '请编辑规则并填写每月截止日。' : `每月 ${days} 日截止，截止当天仍可修改上月排班`
        }
        return EDIT_WINDOW[v] ?? '排班修改期限待核对'
      } },
    { title: '每周工时预警', dataIndex: 'weekly_warn_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '周期工时预警', dataIndex: 'period_warn_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '加班合规上限', dataIndex: 'ot_block_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '控制', key: 'ctrl', width: 180,
      render: (_, r) => {
        const tags: string[] = []
        if (r.no_overlap_consecutive_days) tags.push('连续日不重叠')
        if (r.rest_day_no_rest_shift) tags.push('休息日禁排工作班')
        if (r.holiday_no_rest_shift) tags.push('节假日禁排工作班')
        if (r.ot_day_rest_only) tags.push('休息日/节假日有已批准加班时只排休')
        if (r.approval_enabled) tags.push('排班审批')
        return tags.length ? tags.join('、') : '—'
      } },
    { title: '通知', key: 'notify', width: 110,
      render: (_, r) => [r.notify_employee && '员工', r.notify_specialist && '排班专员']
        .filter(Boolean).join('、') || '—' },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('compliance', r as unknown as Record<string, unknown>) },
  ]

  const compHoursCols: ColumnsType<ComprehensiveHoursRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '周期', dataIndex: 'cycle_months', width: 110,
      render: (v: number) => `月（${v}个月）` },
    { title: '标准工时', key: 'std', width: 120,
      render: (_, r) => (r.standard_hours_mode === 'fixed'
        ? `固定 ${r.standard_hours ?? '—'} 小时` : '按排班') },
    { title: '计划生效月', dataIndex: 'effective_month', width: 100,
      render: (v: string | null) => v ?? '—' },
    { title: '超出工时处理', key: 'ot', width: 180,
      render: (_, r) => ({ to_salary: '全部计入加班费', to_comp: '全部转调休',
        split: `最多 ${r.split_salary_hours ?? '—'} 小时计入加班费、${r.split_comp_hours ?? '—'} 小时转调休` }[r.overtime_out_mode]) },
    { title: '不足工时', dataIndex: 'under_hours_mode', width: 120,
      render: (v: string) => ({
        ignore: '不处理', comp_offset: '用调休抵扣', comp_offset_overdraft: '用调休抵扣（按规定透支）',
        defer: '结转下期',
      }[v] ?? v) },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('comprehensiveHours', r as unknown as Record<string, unknown>) },
  ]

  const outingCols: ColumnsType<OutingRuleRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '类型', dataIndex: 'kind', width: 90,
      render: (v: string) => (v === 'trip' ? <Tag color="blue">出差</Tag> : <Tag color="cyan">外出</Tag>) },
    { title: '时长限制', key: 'dur', width: 200,
      render: (_, r) => {
        const fmt = (m: number | null) => (m == null ? '—' : m % 60 === 0 ? `${m / 60}h` : `${m}分`)
        return `最小 ${fmt(r.min_minutes)} / 计时单位 ${fmt(r.step_minutes)} / 最大 ${fmt(r.max_minutes)}`
      } },
    { title: '含上下班需打卡', dataIndex: 'punch_required', width: 130,
      render: (v: boolean) => (v ? <Tag color="green">需要</Tag> : <Tag>不需要</Tag>) },
    { title: '计算含休息日', dataIndex: 'count_rest_days', width: 120,
      render: (v: boolean) => (v ? <Tag color="green">包含</Tag> : <Tag>不包含</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('outing', r as unknown as Record<string, unknown>) },
  ]

  const exemptCols: ColumnsType<ExemptRow> = [
    { title: '类型', dataIndex: 'target_type', width: 90,
      render: (v: string) => (v === 'employee' ? '员工' : '部门') },
    { title: '对象', key: 'target', width: 150,
      render: (_, r) => r.target_name
        ?? (r.target_type === 'department'
          ? departments.find((d) => d.id === r.target_id)?.name ?? `#${r.target_id}`
          : employees.find((e) => e.id === r.target_id)?.name ?? `#${r.target_id}`) },
    { title: '原因', dataIndex: 'reason', width: 220,
      render: (v: string | null) => v ?? '—' },
    { title: '操作', key: 'act', width: 140,
      render: (_, r) => (
        <Space size={0}>
          <AttendanceWriteButton size="small" type="link" onClick={() => openEdit('exempt', r as unknown as Record<string, unknown>)}>编辑</AttendanceWriteButton>
          <AttendanceWriteButton size="small" type="link" danger onClick={() => removeExempt(r.id)}>移除</AttendanceWriteButton>
        </Space>
      ) },
  ]

  const addBtn = (type: string, label: string) => (
    <AttendanceWriteButton size="small" type="primary" ghost icon={<PlusOutlined />} onClick={() => openCreate(type)}>
      {label}
    </AttendanceWriteButton>
  )

  const scopeFields = (types: string[], groupDefaults = false) => (
    <>
      <Form.Item name="scope_type" label="适用范围"
        extra={groupDefaults ? '要用于分组补排，请明确选择部门、职位或员工。'
          : companyScope ? undefined : '请明确选择可管理的部门、职位或员工；空名单不代表全公司。'}>
        <Select onChange={() => form.setFieldValue('scope_values', [])}
          labelRender={groupDefaults ? groupSelectedLabel('适用范围待核对') : undefined}
          options={types.map((t) => ({ value: t, label: SCOPE_LABEL[t] ?? t,
            disabled: !companyScope && (t === 'all' || t === 'employee_type') }))} />
      </Form.Item>
      <Form.Item noStyle shouldUpdate={(p, c2) => p.scope_type !== c2.scope_type}>
        {({ getFieldValue }) => {
          const st = getFieldValue('scope_type')
          if (st === 'department') {
            return (
              <Form.Item name="scope_values" label="适用部门" rules={companyScope ? [] : [{ type: 'array', min: 1, required: true, message: '请选择可管理的部门' }]}>
                <Select mode="multiple" showSearch optionFilterProp="label"
                  labelRender={groupDefaults ? groupSelectedLabel('部门名称待核对') : undefined}
                  placeholder={companyScope && !groupDefaults ? '留空 = 全体部门' : '请选择可管理的部门'}
                  options={departments.map((d) => ({ value: d.id, label: d.name }))} />
              </Form.Item>
            )
          }
          if (st === 'employee') {
            return (
              <Form.Item name="scope_values" label="适用员工" rules={companyScope ? [] : [{ type: 'array', min: 1, required: true, message: '请选择可管理的员工' }]}>
                <Select mode="multiple" showSearch optionFilterProp="label"
                  labelRender={groupDefaults ? groupSelectedLabel('员工姓名待核对') : undefined}
                  placeholder={companyScope && !groupDefaults ? '留空 = 全体员工' : '请选择可管理的员工'}
                  options={employees.map((e) => ({ value: e.id, label: e.name }))} />
              </Form.Item>
            )
          }
          if (st === 'position') {
            return (
              <Form.Item name="scope_values" label="适用职位" rules={companyScope ? [] : [{ type: 'array', min: 1, required: true, message: '请选择可管理的职位' }]}>
                <Select mode="multiple" showSearch optionFilterProp="label"
                  labelRender={groupDefaults ? groupSelectedLabel('职位名称待核对') : undefined}
                  placeholder={companyScope && !groupDefaults ? '留空 = 全部职位' : '请选择可管理的职位'}
                  options={positions.map((p) => ({ value: p.id, label: p.name }))} />
              </Form.Item>
            )
          }
          return null
        }}
      </Form.Item>
    </>
  )

  if (loading) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="考勤设置" />
        <LoadingSkeleton />
      </div>
    )
  }
  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="考勤设置" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  const modalTitle: Record<string, string> = {
    calendar: '工作日历', punch: '打卡方案资料', group: '排班分组', makeup: '补卡规则',
    period: '考勤周期', alert: '异常提醒规则', compliance: '排班合规规则', exempt: '考勤豁免',
    comprehensiveHours: '综合工时规则', outing: '公出规则',
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="考勤设置"
        description="在这里保存企业考勤设置。是否已参与计算，请先查看各分类的说明；保存或设为启用不等于已经生效。"
        extra={<Button icon={<ReloadOutlined />} onClick={() => {
          if (activeCapability !== 'punchTolerance') void load()
          setEmployeeCandidatesAttempt(n => n + 1)
        }}>刷新</Button>}
      />
      {employeeCandidatesState !== 'ready' && <Alert showIcon style={{ marginBottom: 16 }}
        type={employeeCandidatesState === 'error' ? 'error' : 'info'}
        message={employeeCandidatesState === 'error' ? '员工名单未完整加载，请重新加载后再选择员工。' : '正在加载完整员工名单，请稍候再选择员工。'}
        action={employeeCandidatesState === 'error' ? <Button size="small" onClick={() => setEmployeeCandidatesAttempt(n => n + 1)}>重新加载员工名单</Button> : undefined}
      />}
      {activeCapability !== 'punchTolerance' && <AttendanceCapabilityNotice capabilityKey={activeCapability === 'periodLocks' ? 'period' : activeCapability} />}
      {['periodLocks', 'dayOwnership', 'compliance', 'outing', 'exempt'].includes(activeCapability) && <CompanyAttendanceNotice />}
      <Card>
        <Tabs activeKey={activeCapability} onChange={setActiveCapability}
          items={[
            { key: 'periodLocks', label: '期间锁定', children: <><AttendancePeriodReviewPanel employees={employees} /><AttendanceLocksPanel employees={employees} /></> },
            { key: 'dayOwnership', label: '跨天归属', children: <DayOwnershipPanel employees={employees} positions={positions} departments={departments} /> },
            {
              key: 'calendar', label: '工作日历',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('calendar', '创建日历')}</Space>
                  <Table rowKey="id" size="small" columns={calCols} dataSource={calendars} pagination={false}
                    locale={{ emptyText: '还没有工作日历——先创建一个（如「做五休二」）' }} />
                </>
              ),
            },
            {
              key: 'punch', label: '打卡方式',
              children: (
                <>
                  <Alert type="info" showIcon style={{ marginBottom: 12 }}
                    message="考勤管理员在「考勤管理 → 考勤数据导入」上传公司已核对的打卡记录。"
                    description="这里的打卡方案供查阅和维护。员工在公司的打卡系统打卡，定位、办公网络和拍照也由该系统按公司要求核对。" />
                  <Space style={{ marginBottom: 12 }}>{addBtn('punch', '创建打卡方案资料')}</Space>
                  <Table rowKey="id" size="small" columns={punchCols} dataSource={punchMethods} pagination={false}
                    locale={{ emptyText: '暂无打卡方案资料' }} />
                </>
              ),
            },
            ...(canReadAttendance ? [{
              key: 'punchTolerance', label: '迟到早退宽限',
              children: <AttendancePunchTolerancePanel employees={employees}
                candidatesReady={employeeCandidatesState === 'ready'} refreshAttempt={employeeCandidatesAttempt} />,
            }] : []),
            {
              key: 'group', label: '排班分组',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('group', '创建排班分组')}</Space>
                  <Table rowKey="id" size="small" columns={groupCols} dataSource={groups} pagination={false}
                    locale={{ emptyText: '还没有排班分组——出勤时间/空间类似的员工可统一排班' }} />
                  <GroupTimezoneEffective groups={groups} employees={employees} ready={employeeCandidatesState === 'ready'} />
                </>
              ),
            },
            {
              key: 'makeup', label: '补卡规则',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('makeup', '创建补卡规则')}</Space>
                  <Table rowKey="id" size="small" columns={makeupCols} dataSource={makeupRules} pagination={false}
                    locale={{ emptyText: '还没有补卡规则——默认规则其他情况，多规则按适用范围优先级匹配' }} />
                </>
              ),
            },
            {
              key: 'period', label: '考勤周期',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('period', '创建周期')}</Space>
                  <Table rowKey="id" size="small" columns={periodCols} dataSource={periods} pagination={false}
                    locale={{ emptyText: '还没有考勤周期——默认周期为自然月 1 号至月底' }} />
                  {payrollPeriods}
                </>
              ),
            },
            {
              key: 'alert', label: '异常提醒',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('alert', '创建提醒规则')}</Space>
                  <Table rowKey="id" size="small" columns={alertCols} dataSource={alertRules} pagination={false}
                    locale={{ emptyText: '还没有自定义提醒规则。员工缺卡提醒按本页说明发送。' }} />
                </>
              ),
            },
            {
              key: 'compliance', label: '排班合规',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('compliance', '创建合规规则')}</Space>
                  <Table rowKey="id" size="small" columns={compCols} dataSource={compliances} pagination={false}
                    locale={{ emptyText: '还没有排班合规规则；保存后请查看下方实际支持的检查' }} />
                  <ScheduleOverlapPanel employees={employees} sources={compliances} />
                  <ScheduleChangeVersionPanel employees={employees} sources={compliances} candidatesReady={employeeCandidatesState === 'ready'} />
                  <ScheduleEditWindowPanel employees={employees} sources={compliances} />
                  <ScheduleWeekVersionPanel employees={employees} sources={compliances} />
                  <ScheduleCalendarVersionPanel employees={employees} sources={compliances} calendars={calendars} />
                  <OvertimeCapPreviewPanel employees={employees} sources={compliances} periods={periods} />
                  <OvertimeCapVersionPanel employees={employees} sources={compliances} periods={periods} />
                  <SchedulePeriodVersionPanel employees={employees} sources={compliances} periods={periods} />
                </>
              ),
            },
            {
              key: 'comprehensiveHours', label: '综合工时',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('comprehensiveHours', '创建综合工时规则')}</Space>
                  <Table rowKey="id" size="small" columns={compHoursCols} dataSource={comprehensiveHours} pagination={false}
                    locale={{ emptyText: '还没有综合工时规则。请先设置适用人员、周期和标准工时，启用后可按员工核对。' }} />
                  <ComprehensiveHoursPreview canConfirm={attendanceAccess.can('write')} canChooseSalaryMonth={canChooseSalaryMonth} rules={comprehensiveHours} employees={employees} peopleReady={employeeCandidatesState === 'ready'} />
                </>
              ),
            },
            {
              key: 'outing', label: '公出规则',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('outing', '创建公出规则')}</Space>
                  <Table rowKey="id" size="small" columns={outingCols} dataSource={outingRules} pagination={false}
                    locale={{ emptyText: '暂无公出规则——出差/外出的时长限制与打卡要求在此配置' }} />
                  <PublicOutingPreviewPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sources={outingRules} />
                  <PublicOutingPreviewPanel byVersion employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sources={outingRules} />
                  <PublicOutingPreviewPanel byVersion trip employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sources={outingRules} />
                  <PublicOutingPreviewPanel byVersion trial employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sources={outingRules} />
                  <OutingExecutionPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
                  <TripExecutionPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
                  <PublicAttendancePanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
                  <OutingPunchOverlapPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
          <PublicOutingRuleVersionsPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sources={outingRules} />
                </>
              ),
            },
            {
              key: 'exempt', label: '考勤豁免',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('exempt', '添加豁免')}</Space>
                  <Table rowKey="id" size="small" columns={exemptCols} dataSource={exempts} pagination={false}
                    locale={{ emptyText: '尚未保存豁免设置；目前不会据此免除打卡或考勤异常' }} />
                  <ExemptExecutionPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
          <ExemptFullPreviewPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} />
                  <ExemptReviewVersionsPanel employees={employees} candidatesReady={employeeCandidatesState === 'ready'} sourceRevision={JSON.stringify(exempts)} sources={exempts.map(e => ({ id: e.id, name: `原设置编号${e.id} · ${e.target_type === 'employee' ? e.target_name ?? `员工编号${e.target_id}` : departments.find(d => d.id === e.target_id)?.name ?? `直属部门编号${e.target_id}`}` }))} />
                </>
              ),
            },
          ]}
        />
      </Card>

      <AttendanceWriteModal
        title={`${editingId != null ? '编辑' : '创建'}${modalTitle[modalType ?? ''] ?? ''}`}
        open={modalType !== null}
        onOk={() => void submit()}
        onCancel={closeModal}
        confirmLoading={saving}
        okText="保存"
        destroyOnClose
        width={560}
      >
        {modalType && <AttendanceCapabilityNotice capabilityKey={modalType} />}
        <Form form={form} layout="vertical">
          {modalType === 'calendar' && (
            <>
              <Form.Item name="name" label="日历名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 做五休二" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.rest_kind !== c2.rest_kind}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="rest_kind" label="类型" rules={[{ required: true }]}>
                      <Select options={[
                        { value: 'weekly', label: '按周休息' },
                        { value: 'monthly', label: '按月休息' },
                        { value: 'none', label: '无固定休息日（轮班）' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('rest_kind') === 'weekly' && (
                      <Form.Item name="rest_weekdays" label="休息日"
                        extra="周六周日默认">
                        <Select mode="multiple" options={WEEKDAY_NAMES.map((n, i) => ({ value: String(i), label: n }))} />
                      </Form.Item>
                    )}
                    {getFieldValue('rest_kind') === 'monthly' && (
                      <Form.Item name="rest_month_days" label="每月休息日">
                        <Input placeholder="如 1,15（逗号分隔）" />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="rest_shift_id" label="供排班参考的休息班"
                extra="可选。节假日和休息日的班次均由考勤管理员安排。">
                <Select allowClear placeholder="不指定"
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="sync_legal_holiday" label="记录本日历的节假日安排" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.sync_legal_holiday !== c2.sync_legal_holiday}>
                {({ getFieldValue }) => (
                  getFieldValue('sync_legal_holiday') ? (
                    <Form.Item name="holiday_region" label="节假日地区"
                      extra="这里记录地区。请由考勤管理员维护公司确认的节假日和调休补班日期。">
                      <Select showSearch optionFilterProp="label" placeholder="中国大陆"
                        options={[{ value: '中国大陆', label: '中国大陆' }]} />
                    </Form.Item>
                  ) : null
                )}
              </Form.Item>
              <Form.Item name="is_default" label="设为默认日历" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'punch' && (
            <>
              <Form.Item name="name" label="方案名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 总部打卡方案" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.kind !== c2.kind}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="kind" label="资料类型" rules={[{ required: true }]}>
                      <Select options={Object.entries(PUNCH_KIND).map(([value, label]) => ({ value, label }))} />
                    </Form.Item>
                    {getFieldValue('kind') === 'location' && (
                      <>
                        <Form.Item name="latitude" label="纬度"
                          extra="填写原打卡方案记录的坐标。">
                          <InputNumber min={-90} max={90} step={0.000001} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item name="longitude" label="经度">
                          <InputNumber min={-180} max={180} step={0.000001} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item name="radius_meters" label="原方案地点半径（米）">
                          <InputNumber min={10} max={10000} style={{ width: '100%' }} />
                        </Form.Item>
                      </>
                    )}
                    {getFieldValue('kind') === 'wifi' && (
                      <>
                        <Form.Item name="wifi_name" label="原方案办公网络名称"><Input /></Form.Item>
                        <Form.Item name="wifi_mac" label="原方案 MAC 地址"><Input /></Form.Item>
                      </>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="photo_required" label="原方案要求拍照" valuePropName="checked"
                extra="需要拍照时，由公司的打卡系统处理。">
                <Switch />
              </Form.Item>
              <Form.Item name="is_default" label="原方案设为默认" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="enabled" label="原方案已启用" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'group' && (
            <>
              <Form.Item name="name" label="分组名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 总部标准组" />
              </Form.Item>
              <Form.Item name="calendar_id" label="工作日历" rules={[{ required: true, message: '必选' }]}>
                <Select placeholder="选择该分组使用的工作日历"
                  labelRender={groupSelectedLabel('工作日历名称待核对')}
                  options={calendars.map((c) => ({ value: c.id, label: c.name }))} />
              </Form.Item>
              <Form.Item name="shift_ids" label="可用班次"
                extra="留空 = 不限制（全部班次可用）">
                <Select mode="multiple" placeholder="留空为全部班次"
                  labelRender={groupSelectedLabel('班次名称待核对')}
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="default_shift_id" label="默认班次"
                extra="考勤管理员可在排班计划用这个班次补排空白日期，确认后才保存。">
                <Select allowClear placeholder="不指定"
                  labelRender={groupSelectedLabel('班次名称待核对')}
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="auto_default_shift_id" label="分组排班参考班次"
                extra="这里只记录常用班次。请由考勤管理员为员工安排实际班次。">
                <Select allowClear placeholder="不指定"
                  labelRender={groupSelectedLabel('班次名称待核对')}
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="employee_can_choose_shift" label="员工可选择班次" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="multi_shift_per_day" label="一天可多班次" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="punch_method_ids" label="原打卡方案"
                extra="保留分组关联的方案资料，实际打卡按公司打卡系统办理。">
                <Select mode="multiple" placeholder="选择分组关联的方案资料"
                  labelRender={groupSelectedLabel('打卡方案名称待核对')}
                  options={punchMethods.map((p) => ({ value: p.id, label: p.name }))} />
              </Form.Item>
              <Form.Item name="timezone" label="排班所在地时区" extra="有夏令时的地区请选择城市。保存分组后，请到“员工排班时区”选员工和生效排班日。">
                <GroupTimezoneSelect />
              </Form.Item>
              <Form.Item name="photo_required" label="原方案要求拍照" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="outside_policy" label="原方案半径外处理">
                <Select options={[
                  { value: 'outing', label: '外勤打卡' },
                  { value: 'forbid', label: '禁止打卡' },
                  { value: 'approve', label: '需要审批' },
                ]} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.outside_policy !== c2.outside_policy}>
                {({ getFieldValue }) => (
                  getFieldValue('outside_policy') === 'outing' ? (
                    <>
                      <Form.Item name="outside_photo" label="原方案外勤拍照要求" valuePropName="checked">
                        <Switch />
                      </Form.Item>
                      <Form.Item name="outside_face" label="原方案外勤人脸识别要求" valuePropName="checked">
                        <Switch />
                      </Form.Item>
                    </>
                  ) : null
                )}
              </Form.Item>
              <Form.Item name="specialist_user_id" label="排班专员"
                extra="留空时由人事负责该分组排班">
                <Select allowClear showSearch optionFilterProp="label"
                  labelRender={groupSelectedLabel('排班专员姓名待核对')}
                  options={specialists.map((s) => ({ value: s.user_id, label: s.name }))} />
              </Form.Item>
              {scopeFields(['department', 'employee', 'position'], true)}
            </>
          )}
          {modalType === 'makeup' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 生产线补卡规则" />
              </Form.Item>
              <Form.Item name="belong_mode" label="补卡归属">
                <Select options={[
                  { value: 'schedule_day', label: '按排班日归属' },
                  { value: 'natural_day', label: '按自然日归属' },
                ]} />
              </Form.Item>
              <Form.Item name="allow_both_punches" label="允许两侧都缺卡时同时申请" valuePropName="checked"
                extra="两张卡一起审批和撤销。批准后计两次，由有全公司考勤权限的 HR 设置。">
                <Switch />
              </Form.Item>
              <Form.Item name="allow_punch_correction" label="允许更正已有设备卡" valuePropName="checked"
                extra="只更正一张来源可核对的设备卡。须写明原因，由他人审批，批准后计一次。">
                <Switch />
              </Form.Item>
              <Form.Item name="require_reason" label="补卡原因必填" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="reasons" label="可选补卡原因（逗号分隔）">
                <Input placeholder="忘打卡,打卡机故障,外勤" />
              </Form.Item>
              <Form.Item name="monthly_limit" label="每月补卡次数上限" extra="0 = 不限">
                <InputNumber min={0} max={99} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => Number(p.monthly_limit) > 0 !== (Number(c2.monthly_limit) > 0)}>
                {({ getFieldValue }) => (
                  Number(getFieldValue('monthly_limit')) > 0 ? (
                    <Form.Item name="monthly_limit_start_day" label="每月次数从 N 号起算"
                      extra="按排班日期计次。留空从每月 1 号起算，短月没有该日时从月末起算。">
                      <InputNumber min={1} max={31} style={{ width: '100%' }} />
                    </Form.Item>
                  ) : null
                )}
              </Form.Item>
              <Form.Item name="daily_limit" label="每日补卡次数上限" extra="0 = 不限">
                <InputNumber min={0} max={99} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="deadline_mode" label="补卡时限">
                <Select options={[
                  { value: 'natural_days', label: '可申请过去 N 自然日的补卡' },
                  { value: 'current_month', label: '仅允许补当前考勤周期内的卡' },
                  { value: 'next_month_n_day', label: '可在次月 N 日前申请补卡' },
                ]} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.deadline_mode !== c2.deadline_mode}>
                {({ getFieldValue }) => (
                  <>
                    {getFieldValue('deadline_mode') === 'natural_days' && (
                      <Form.Item name="defer_days_limit" label="N（自然日）" extra="0 = 不限">
                        <InputNumber min={0} max={365} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                    {getFieldValue('deadline_mode') === 'current_month' && (
                      <Typography.Text type="secondary">
                        提交日和排班日期必须在员工同一个考勤周期内。请先设置员工适用的考勤周期。
                      </Typography.Text>
                    )}
                    {getFieldValue('deadline_mode') === 'next_month_n_day' && (
                      <Form.Item name="next_month_deadline_day" label="次月 N 日前"
                        extra="按排班日期所在月份的次月计算，截止日当天可提交。若次月没有该日，以月末为截止日。">
                        <InputNumber min={1} max={31} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="allowed_types" label="允许补卡类型"
                extra="逗号分隔：缺卡,迟到,早退；留空 = 不限">
                <Input placeholder="缺卡,迟到,早退" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.hint_mode !== c2.hint_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="hint_mode" label="补卡申请提示"
                      extra="只显示员工本人已核对的考勤异常">
                      <Select options={[
                        { value: 'none', label: '不展示' },
                        { value: 'recent_days', label: '显示当天及此前 N 天的异常' },
                        { value: 'whole_month', label: '显示当前考勤周期内截至当天的异常' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('hint_mode') === 'recent_days' && (
                      <Form.Item name="hint_recent_days" label="N（天）">
                        <InputNumber min={1} max={92} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="work_time_only" label="仅允许补工作时间内的卡" valuePropName="checked">
                <Switch />
              </Form.Item>
              {scopeFields(['department', 'employee'])}
              <Form.Item name="is_default" label="设为其他情况规则" valuePropName="checked"
                extra="其他规则都不匹配时使用">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'period' && (
            <>
              <Form.Item name="name" label="周期名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 月度周期（11号至次月10号）" />
              </Form.Item>
              <Form.Item name="start_day" label="开始日" rules={[{ required: true }]}>
                <InputNumber min={1} max={31} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="end_day" label="结束日"
                extra=">31 表示次月（如 41 = 次月10号）" rules={[{ required: true }]}>
                <InputNumber min={1} max={62} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.lock_mode !== c2.lock_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="lock_mode" label="月报锁定方式设置">
                      <Select options={[
                        { value: 'manual', label: '手动锁定' },
                        { value: 'auto', label: '自动锁定（仅保存）' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('lock_mode') === 'auto' && (
                      <Form.Item name="auto_lock_days" label="预设自动锁定天数（仅保存）">
                        <InputNumber min={1} max={60} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="require_confirm" label="月报需员工确认（仅保存）" valuePropName="checked"
                extra="请到“期间锁定 → 员工周期确认”发送周期摘要。">
                <Switch />
              </Form.Item>
              <Form.Item name="notify_employee" label="锁定月报时通知员工（仅保存）" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="pending_doc_action" label="锁定后进行中的考勤单据">
                <Select options={[
                  { value: 'keep', label: '不处理' },
                  { value: 'void', label: '作废' },
                ]} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.lock_restrict !== c2.lock_restrict}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="lock_restrict" label="锁定后限制申请单据" valuePropName="checked"
                      extra="如：锁定后禁止再补提上月请假/补卡">
                      <Switch />
                    </Form.Item>
                    {getFieldValue('lock_restrict') && (
                      <Form.Item name="locked_types" label="锁定后禁止申请的类型"
                        extra="逗号分隔，如 leave,makeup,overtime；留空 = 禁止全部">
                        <Input placeholder="leave,makeup,overtime" />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              {scopeFields(['all', 'department', 'position', 'employee_type'])}
              <Form.Item name="is_default" label="设为默认周期" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'alert' && (
            <>
              <Form.Item name="target" label="提醒对象" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'employee', label: '员工本人' },
                  { value: 'mgr_leader', label: '直属领导' },
                  { value: 'dept_leader', label: '部门负责人' },
                  { value: 'schedule_specialist', label: '排班专员' },
                ]} />
              </Form.Item>
              <Form.Item name="alert_type" label="提醒类型">
                <Select options={[
                  { value: 'attendance', label: '出勤异常' },
                  { value: 'missed_punch', label: '漏卡' },
                  { value: 'schedule_forget', label: '排班遗忘' },
                ]} />
              </Form.Item>
              <Form.Item name="alert_time" label="提醒时间点"
                extra="按小时和分钟填写，例如 18:30。此时间仅保存。">
                <Input placeholder="18:30" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.cycle !== c2.cycle}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="cycle" label="提醒周期">
                      <Select options={[
                        { value: 'day', label: '按日' },
                        { value: 'week', label: '按周' },
                        { value: 'month', label: '按月' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('cycle') === 'week' && (
                      <Form.Item name="weekdays" label="提醒日">
                        <Select mode="multiple" options={WEEKDAY_NAMES.map((n, i) => ({ value: String(i), label: n }))} />
                      </Form.Item>
                    )}
                    {getFieldValue('cycle') === 'month' && (
                      <Form.Item name="month_day" label="每月提醒日">
                        <InputNumber min={1} max={31} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                    <Form.Item name="scope" label="提醒范围">
                      <Select options={[
                        { value: 'this_week', label: '本周' },
                        { value: 'last_week', label: '上周' },
                        { value: 'last_workday', label: '上一工作日' },
                        { value: 'this_month', label: '本月' },
                        { value: 'last_month', label: '上月' },
                      ]} />
                    </Form.Item>
                  </>
                )}
              </Form.Item>
              <Form.Item name="channels" label="提醒方式">
                <Select options={[
                  { value: 'app', label: '站内消息' },
                  { value: 'email', label: '邮件' },
                  { value: 'app,email', label: '站内 + 邮件' },
                ]} />
              </Form.Item>
              <Form.Item name="enabled" label="启用" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'compliance' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 36小时合规" />
              </Form.Item>
              {scopeFields(['all', 'department', 'position', 'employee'])}
              <Form.Item noStyle shouldUpdate={(p, c2) => p.edit_window !== c2.edit_window}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="edit_window" label="排班修改窗口">
                      <Select options={Object.entries(EDIT_WINDOW).map(([value, label]) => ({ value, label }))} />
                    </Form.Item>
                    {(getFieldValue('edit_window') === 'next_n_days' || getFieldValue('edit_window') === 'day_of_month') && (
                      <Form.Item name="edit_window_days" label={getFieldValue('edit_window') === 'day_of_month' ? '每月截止日' : '提前天数'} initialValue={7}
                        extra={getFieldValue('edit_window') === 'day_of_month' ? '截止日当天仍可改上月，次日起仅可改本月及以后；短月取月末，更早月份不可改。' : '填 0 可修改今天及以后的排班。填 3 可修改从今天往后推 3 天起的排班。'}
                        rules={[{ required: true, message: getFieldValue('edit_window') === 'day_of_month' ? '请填写每月截止日' : '请填写提前天数' }, { type: 'integer', min: getFieldValue('edit_window') === 'day_of_month' ? 1 : 0, max: getFieldValue('edit_window') === 'day_of_month' ? 31 : 92, message: getFieldValue('edit_window') === 'day_of_month' ? '请填写1至31的整数' : '请填写0至92的整数' }]}>
                        <InputNumber min={getFieldValue('edit_window') === 'day_of_month' ? 1 : 0} max={getFieldValue('edit_window') === 'day_of_month' ? 31 : 92} step={1} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="weekly_warn_hours" label="每周排班工时预警（小时）">
                <InputNumber min={0} max={168} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="period_warn_hours" label="周期排班工时预警（小时）">
                <InputNumber min={0} max={744} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="ot_block_hours" label="周期加班合规上限（小时）"
                extra="这里只保存来源设置。请在下方核对、保存加班上限版本并另行启用，才会检查申请及最终批准；普通排班不拦。">
                <InputNumber min={0} max={744} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="no_overlap_consecutive_days" label="连续两天班次不可重叠" valuePropName="checked"
                extra={SCHEDULE_OVERLAP_HINT}>
                <Switch />
              </Form.Item>
              <Form.Item name="rest_day_no_rest_shift" label="日历休息日禁止排工作班" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="holiday_no_rest_shift" label="节假日禁止排工作班" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="ot_day_rest_only" label="休息日、节假日有已批准加班时只能排休息班" valuePropName="checked"
                extra="正常工作日加班不触发本项；只认未取消且来源可核对的已批准申请。请在下方逐日预览后另存版本并启用，旧版本不会自动增加这项限制。">
                <Switch />
              </Form.Item>
              <Form.Item name="approval_enabled" label="排班审批" valuePropName="checked"
                extra="保存这项规则后，到下方“排班变更审批”选择员工和日期，再启用方案。">
                <Switch />
              </Form.Item>
              <Form.Item name="notify_employee" label="排班变更通知员工本人" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="notify_specialist" label="排班变更通知排班专员" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'comprehensiveHours' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 生产部综合工时（季度）" />
              </Form.Item>
              {scopeFields(['position', 'employee'])}
              <Form.Item name="cycle_months" label="综合工时周期（月）"
                extra="以 N 个自然月为一个核算周期">
                <InputNumber min={1} max={12} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.standard_hours_mode !== c2.standard_hours_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="standard_hours_mode" label="周期标准工时">
                      <Select options={[
                        { value: 'fixed', label: '固定标准工时' },
                        { value: 'shift', label: '按排班计算' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('standard_hours_mode') === 'fixed' && (
                      <Form.Item name="standard_hours" label="固定标准工时（小时/周期）">
                        <InputNumber min={0} max={2000} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="effective_month" label="计划生效月"
                extra="按年和月填写，例如 2026-07。综合工时从这个月开始划分核算周期。">
                <Input placeholder="2026-07" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.settle_mode !== c2.settle_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="settle_mode" label="结算周期设置（仅保存）"
                      extra="请在本页按员工和月份预览，周期结束后确认结转或结清。">
                      <Select options={[
                        { value: 'current', label: '当前周期' },
                        { value: 'previous', label: '上一周期' },
                        { value: 'before_n', label: '前 N 个周期' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('settle_mode') === 'before_n' && (
                      <Form.Item name="settle_n" label="N（周期数）">
                        <InputNumber min={1} max={24} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.overtime_out_mode !== c2.overtime_out_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="overtime_out_mode" label="超出工时处理">
                      <Select options={[
                        { value: 'to_salary', label: '全部计入加班费' },
                        { value: 'to_comp', label: '全部转调休' },
                        { value: 'split', label: '限额拆分（剩余结转下周期）' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('overtime_out_mode') === 'split' && (
                      <>
                        <Form.Item name="split_salary_hours" label="优先计入加班费的小时上限">
                          <InputNumber min={0} max={2000} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item name="split_comp_hours" label="转调休的小时上限">
                          <InputNumber min={0} max={2000} style={{ width: '100%' }} />
                        </Form.Item>
                      </>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.under_hours_mode !== c2.under_hours_mode}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="under_hours_mode" label="不足工时">
                      <Select options={[
                        { value: 'ignore', label: '不处理' },
                        { value: 'defer', label: '结转下期' },
                        { value: 'comp_offset', label: '调休额度抵扣（不足结转下期）' },
                        { value: 'comp_offset_overdraft', label: '调休额度抵扣（按假别规则透支，余量结转）' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('under_hours_mode') === 'defer' && (
                      <Form.Item name="defer_max_hours" label="结转小时上限（仅保存）">
                        <InputNumber min={0} max={2000} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="day_hours_ratio" label="每日折算小时数（仅保存）"
                extra="实际调休抵扣按调休假别规则核对。">
                <InputNumber min={1} max={24} step={0.5} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="holiday_hours_mode" label="节假日工时归属"
                extra="选按自然日核对时，遇到周期边界的跨夜记录，需先核对工时来源。">
                <Select options={[
                  { value: 'natural_day', label: '按自然日核对工时' },
                  { value: 'schedule_day', label: '工时归属于排班日' },
                ]} />
              </Form.Item>
            </>
          )}
          {modalType === 'outing' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 华东区域出差规则" />
              </Form.Item>
              <Form.Item name="kind" label="类型" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'trip', label: '出差' },
                  { value: 'outing', label: '外出' },
                ]} />
              </Form.Item>
              <Form.Item name="min_minutes" label="最小时长（分钟）">
                <InputNumber min={0} max={10080} step={30} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="step_minutes" label="时长计时单位（分钟）"
                extra="申请时长按计时单位取整，如 30 = 半小时粒度">
                <InputNumber min={1} max={1440} step={30} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="max_minutes" label="最大时长（分钟）">
                <InputNumber min={0} max={10080} step={60} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="punch_required" label="区间含上下班需打卡" valuePropName="checked"
                extra="出差/外出申请时间区间包含上班或下班时间点时，要求正常打卡">
                <Switch />
              </Form.Item>
              <Form.Item name="count_rest_days" label="时长计算包含休息日" valuePropName="checked">
                <Switch />
              </Form.Item>
              {scopeFields(['all', 'department', 'position', 'employee'])}
            </>
          )}
          {modalType === 'exempt' && (
            <>
              <Form.Item name="target_type" label="类型" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'employee', label: '员工' },
                  { value: 'department', label: '部门' },
                ]} />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.target_type !== c2.target_type}>
                {({ getFieldValue }) => (
                  getFieldValue('target_type') === 'department' ? (
                    <Form.Item name="target_id" label="部门" rules={[{ required: true, message: '必选' }]}>
                      <Select showSearch optionFilterProp="label"
                        options={departments.map((d) => ({ value: d.id, label: d.name }))} />
                    </Form.Item>
                  ) : (
                    <Form.Item name="target_id" label="员工" rules={[{ required: true, message: '必选' }]}>
                      <Select showSearch optionFilterProp="label"
                        options={employees.map((e) => ({ value: e.id, label: e.name }))} />
                    </Form.Item>
                  )
                )}
              </Form.Item>
              <Form.Item name="reason" label="豁免原因">
                <Input placeholder="如 外派驻场，免打卡" />
              </Form.Item>
            </>
          )}
        </Form>
      </AttendanceWriteModal>
    </div>
  )
}
