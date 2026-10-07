/**
 * 考勤设置页（W16 完整版：复刻 iHR360「考勤设置」——8 组配置全部可新建/编辑/启停）。
 *
 * W15 的问题（用户反馈①）：只有新建没有编辑、排班分组连新建都没有、
 * 大量字段（经纬度/归属日/锁定限制/提醒方式/补卡归属/适用范围）没暴露。
 *
 * 后端契约：/v1/attendance/settings/*（attendance_settings.py）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Switch,
  Table, Tabs, Tag,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api, orgApi } from '../api/client'
import { hrApi } from '../api/hr'
import { schedulingApi } from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'


/* ---------------- 类型 ---------------- */

interface WorkCalendarRow {
  id: number; name: string; rest_kind: string
  rest_weekdays: string | null; rest_month_days: string | null
  sync_legal_holiday: boolean; rest_shift_id: number | null
  special_dates: { date: string; to_rest: boolean }[] | null
  is_default: boolean
}
interface PunchMethodRow {
  id: number; name: string; kind: string
  latitude: number | null; longitude: number | null
  radius_meters: number | null; wifi_name: string | null; wifi_mac: string | null
  is_default: boolean; enabled: boolean
}
interface GroupRow {
  id: number; name: string; calendar_id: number | null
  shift_ids: number[] | null; default_shift_id: number | null
  punch_method_ids: number[] | null; specialist_user_id: number | null
  specialist_name?: string | null
  scope_type: string; scope_values: number[] | null; status: string
}
interface MakeupRuleRow {
  id: number; name: string; is_default: boolean; allow_makeup: boolean
  require_reason: boolean; reasons: string[] | null; belong_mode: string
  monthly_limit: number; daily_limit: number; defer_days_limit: number
  work_time_only: boolean; scope_type: string; scope_values: number[] | null
  status: string
}
interface PeriodRow {
  id: number; name: string; start_day: number; end_day: number
  cross_month: boolean; lock_mode: string; auto_lock_days: number | null
  require_confirm: boolean; lock_restrict: boolean; locked_types: string | null
  scope_type: string; scope_values: number[] | null
  is_default: boolean; status: string
}
interface AlertRuleRow {
  id: number; target: string; cycle: string; weekdays: string | null
  month_day?: number | null; scope: string; channels: string; enabled: boolean
}
interface ComplianceRow {
  id: number; name: string; edit_window: string; edit_window_days: number | null
  weekly_warn_hours: number | null; period_warn_hours: number | null
  ot_block_hours: number | null
  notify_employee: boolean; notify_specialist: boolean
  scope_type: string; scope_values: number[] | null; status: string
}
interface ExemptRow {
  id: number; target_type: string; target_id: number
  target_name: string | null; reason: string | null
}

interface ShiftOption { id: number; name: string }
interface UserOption { user_id: number; name: string }

/* ---------------- 常量 ---------------- */

const REST_KIND: Record<string, string> = { weekly: '按周休息', monthly: '按月休息', none: '无固定休息日' }
const PUNCH_KIND: Record<string, string> = { location: '地点考勤', wifi: 'WiFi考勤', machine: '考勤机', self: '自主签到' }
const WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const ALERT_TARGET: Record<string, string> = {
  employee: '员工本人', mgr_leader: '直属领导', dept_leader: '部门负责人', schedule_specialist: '排班专员',
}
const ALERT_SCOPE: Record<string, string> = {
  this_week: '本周', last_week: '上周', last_workday: '上一工作日',
  this_month: '本月', last_month: '上月',
}
const EDIT_WINDOW: Record<string, string> = {
  last_month: '仅可编辑上月及之后', this_month: '仅可编辑本月及之后',
  next_n_days: '仅可编辑 N 天之后', day_of_month: '每月 N 号后不可编辑上月',
}
const SCOPE_LABEL: Record<string, string> = {
  employee: '指定员工', position: '指定职位', department: '按部门', all: '全体',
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
  specialistCandidates: () => api.get<UserOption[]>('/v1/attendance/settings/specialist-candidates'),
}

/* ---------------- 页面 ---------------- */

export default function AttendanceSettingsPage() {
  const { message: toast } = App.useApp()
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

  // 下拉候选：班次 / 排班专员
  const [shifts, setShifts] = useState<ShiftOption[]>([])
  const [specialists, setSpecialists] = useState<UserOption[]>([])
  const [departments, setDepartments] = useState<{ id: number; name: string }[]>([])
  const [employees, setEmployees] = useState<{ id: number; name: string }[]>([])

  // Modal：type + editingId（null = 新建）
  const [modalType, setModalType] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [c, p, g, m, pd, ar, cp, ex] = await Promise.all([
        settingsApi.calendars(), settingsApi.punchMethods(), settingsApi.groups(),
        settingsApi.makeupRules(), settingsApi.periods(), settingsApi.alertRules(),
        settingsApi.compliances(), settingsApi.exempts(),
      ])
      setCalendars(c); setPunchMethods(p); setGroups(g); setMakeupRules(m)
      setPeriods(pd); setAlertRules(ar); setCompliances(cp); setExempts(ex)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  // 下拉候选加载（失败不阻塞页面）
  useEffect(() => {
    void (async () => {
      try {
        const [sh, roster, dept, sp] = await Promise.all([
          schedulingApi.listShifts(),
          hrApi.roster({ page: 1, page_size: 200 }),
          orgApi.listDepartments(),
          settingsApi.specialistCandidates(),
        ])
        setShifts(sh.map((s) => ({ id: s.id, name: s.name })))
        setEmployees((roster.items || []).map((x) => ({ id: x.id, name: `${x.name}（${x.employee_no}）` })))
        setDepartments(dept.map((d) => ({ id: d.id, name: d.name })))
        setSpecialists(sp)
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
      group: { scope_type: 'department', status: 'active' },
      makeup: { belong_mode: 'schedule_day', monthly_limit: 3, defer_days_limit: 7, allow_makeup: true, scope_type: 'department' },
      period: { start_day: 1, end_day: 31, lock_mode: 'manual', scope_type: 'all' },
      alert: { target: 'employee', cycle: 'week', weekdays: ['1', '5'], scope: 'this_week', channels: 'app', enabled: true },
      compliance: { edit_window: 'this_month', scope_type: 'all', notify_employee: true },
      exempt: { target_type: 'employee' },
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
          rest_shift_id: v.rest_shift_id ?? null,
          is_default: !!v.is_default,
        }
      case 'punch':
        return {
          name: v.name, kind: v.kind,
          latitude: v.latitude ?? null, longitude: v.longitude ?? null,
          radius_meters: v.radius_meters ?? null,
          wifi_name: v.wifi_name ?? null, wifi_mac: v.wifi_mac ?? null,
          is_default: !!v.is_default, enabled: v.enabled !== false,
        }
      case 'group':
        return {
          name: v.name, calendar_id: v.calendar_id ?? null,
          shift_ids: ((v.shift_ids as number[] | null) ?? []).length ? v.shift_ids : null,
          default_shift_id: v.default_shift_id ?? null,
          punch_method_ids: ((v.punch_method_ids as number[] | null) ?? []).length ? v.punch_method_ids : null,
          specialist_user_id: v.specialist_user_id ?? null,
          scope_type: v.scope_type ?? 'department',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
        }
      case 'makeup':
        return {
          name: v.name, is_default: !!v.is_default,
          allow_makeup: v.allow_makeup !== false,
          require_reason: !!v.require_reason,
          reasons: v.reasons
            ? String(v.reasons).split(/[,，]/).map((s) => s.trim()).filter(Boolean) : null,
          belong_mode: v.belong_mode ?? 'schedule_day',
          monthly_limit: v.monthly_limit ?? 0,
          daily_limit: v.daily_limit ?? 0,
          defer_days_limit: v.defer_days_limit ?? 0,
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
          lock_restrict: !!v.lock_restrict,
          locked_types: v.lock_restrict ? (v.locked_types ?? null) : null,
          scope_type: v.scope_type ?? 'all',
          scope_values: ((v.scope_values as number[] | null) ?? []).map(Number),
          is_default: !!v.is_default,
        }
      case 'alert':
        return {
          target: v.target, cycle: v.cycle,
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
      default:
        return {}
    }
  }

  const submit = async () => {
    if (!modalType) return
    try {
      const raw = await form.validateFields()
      setSaving(true)
      const body = buildBody(modalType, raw)
      const pathMap: Record<string, string> = {
        calendar: 'calendars', punch: 'punch-methods', group: 'groups',
        makeup: 'makeup-rules', period: 'periods', alert: 'alert-rules',
        compliance: 'compliances', exempt: 'exempts',
      }
      const base = `/v1/attendance/settings/${pathMap[modalType]}`
      const res = editingId != null && modalType !== 'exempt'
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

  const editBtn = (type: string, row: Record<string, unknown>) => (
    <Button size="small" type="link" onClick={() => openEdit(type, row)}>编辑</Button>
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
    { title: '同步法定节假日', dataIndex: 'sync_legal_holiday', width: 130,
      render: (v: boolean) => (v ? <Tag color="green">是</Tag> : <Tag>否</Tag>) },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('calendar', r as unknown as Record<string, unknown>) },
  ]

  const punchCols: ColumnsType<PunchMethodRow> = [
    { title: '方案名称', dataIndex: 'name', width: 160 },
    { title: '考勤方式', dataIndex: 'kind', width: 110,
      render: (v: string) => PUNCH_KIND[v] ?? v },
    { title: '位置/网络', key: 'pos', width: 220,
      render: (_, r) => r.kind === 'location'
        ? `${r.latitude ?? '—'}, ${r.longitude ?? '—'}（半径 ${r.radius_meters ?? '—'} 米）`
        : r.kind === 'wifi' ? `${r.wifi_name ?? '—'} / ${r.wifi_mac ?? '—'}` : '—' },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '状态', dataIndex: 'enabled', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('punch', r as unknown as Record<string, unknown>) },
  ]

  const groupCols: ColumnsType<GroupRow> = [
    { title: '分组名称', dataIndex: 'name', width: 160 },
    { title: '工作日历', dataIndex: 'calendar_id', width: 130,
      render: (v: number | null) => calendars.find((c) => c.id === v)?.name ?? '—' },
    { title: '默认班次', dataIndex: 'default_shift_id', width: 130,
      render: (v: number | null) => shifts.find((s) => s.id === v)?.name ?? '—' },
    { title: '打卡方式', dataIndex: 'punch_method_ids', width: 160,
      render: (v: number[] | null) => (v ?? []).length
        ? v!.map((id) => punchMethods.find((p) => p.id === id)?.name ?? `#${id}`).join('、') : '—' },
    { title: '排班专员', dataIndex: 'specialist_name', width: 110,
      render: (v: string | null | undefined, r) => v ?? (r.specialist_user_id ? `#${r.specialist_user_id}` : 'HR') },
    { title: '适用范围', key: 'scope', width: 160,
      render: (_, r) => {
        const label = SCOPE_LABEL[r.scope_type] ?? r.scope_type
        const names = (r.scope_values ?? [])
          .map((id) => departments.find((d) => d.id === id)?.name ?? employees.find((e) => e.id === id)?.name ?? `#${id}`)
          .join('、')
        return names ? `${label}：${names}` : label
      } },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('group', r as unknown as Record<string, unknown>) },
  ]

  const makeupCols: ColumnsType<MakeupRuleRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">兜底</Tag> : '') },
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
    { title: '月报锁定', dataIndex: 'lock_mode', width: 110,
      render: (v: string, r) => (v === 'auto'
        ? <Tag color="orange">自动锁定{r.auto_lock_days ? `（${r.auto_lock_days}天）` : ''}</Tag>
        : <Tag>手动锁定</Tag>) },
    { title: '员工确认', dataIndex: 'require_confirm', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">需要</Tag> : <Tag>不需要</Tag>) },
    { title: '锁定限制', dataIndex: 'lock_restrict', width: 100,
      render: (v: boolean, r) => (v
        ? <Tag color="red">禁{r.locked_types ?? '全部'}</Tag> : '—') },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('period', r as unknown as Record<string, unknown>) },
  ]

  const alertCols: ColumnsType<AlertRuleRow> = [
    { title: '提醒对象', dataIndex: 'target', width: 120,
      render: (v: string) => ALERT_TARGET[v] ?? v },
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
    { title: '状态', dataIndex: 'enabled', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('alert', r as unknown as Record<string, unknown>) },
  ]

  const compCols: ColumnsType<ComplianceRow> = [
    { title: '规则名称', dataIndex: 'name', width: 150 },
    { title: '排班修改窗口', dataIndex: 'edit_window', width: 190,
      render: (v: string, r) => EDIT_WINDOW[v] ?? v + (r.edit_window_days ? `（N=${r.edit_window_days}）` : '') },
    { title: '每周工时预警', dataIndex: 'weekly_warn_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '周期工时预警', dataIndex: 'period_warn_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '加班合规上限', dataIndex: 'ot_block_hours', width: 110, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '通知', key: 'notify', width: 110,
      render: (_, r) => [r.notify_employee && '员工', r.notify_specialist && '排班专员']
        .filter(Boolean).join('、') || '—' },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 80, render: (_, r) => editBtn('compliance', r as unknown as Record<string, unknown>) },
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
          <Button size="small" type="link" onClick={() => openEdit('exempt', r as unknown as Record<string, unknown>)}>编辑</Button>
          <Button size="small" type="link" danger onClick={() => removeExempt(r.id)}>移除</Button>
        </Space>
      ) },
  ]

  const addBtn = (type: string, label: string) => (
    <Button size="small" type="primary" ghost icon={<PlusOutlined />} onClick={() => openCreate(type)}>
      {label}
    </Button>
  )

  const scopeFields = (types: string[]) => (
    <>
      <Form.Item name="scope_type" label="适用范围">
        <Select options={types.map((t) => ({ value: t, label: SCOPE_LABEL[t] ?? t }))} />
      </Form.Item>
      <Form.Item noStyle shouldUpdate={(p, c2) => p.scope_type !== c2.scope_type}>
        {({ getFieldValue }) => {
          const st = getFieldValue('scope_type')
          if (st === 'department') {
            return (
              <Form.Item name="scope_values" label="适用部门">
                <Select mode="multiple" showSearch optionFilterProp="label"
                  placeholder="留空 = 全体部门"
                  options={departments.map((d) => ({ value: d.id, label: d.name }))} />
              </Form.Item>
            )
          }
          if (st === 'employee') {
            return (
              <Form.Item name="scope_values" label="适用员工">
                <Select mode="multiple" showSearch optionFilterProp="label"
                  placeholder="留空 = 全体员工"
                  options={employees.map((e) => ({ value: e.id, label: e.name }))} />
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
    calendar: '工作日历', punch: '打卡方案', group: '排班分组', makeup: '补卡规则',
    period: '考勤周期', alert: '异常提醒规则', compliance: '排班合规规则', exempt: '考勤豁免',
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="考勤设置"
        description="对标 i人事 考勤设置：工作日历决定哪天上班休息，排班分组统一排班，补卡/周期/合规/异常提醒按企业制度配置。所有配置支持新建与编辑。"
        extra={<Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}
      />
      <Card>
        <Tabs
          items={[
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
                  <Space style={{ marginBottom: 12 }}>{addBtn('punch', '创建打卡方案')}</Space>
                  <Table rowKey="id" size="small" columns={punchCols} dataSource={punchMethods} pagination={false}
                    locale={{ emptyText: '还没有打卡方案——地点/WiFi/考勤机/自主签到可并行' }} />
                </>
              ),
            },
            {
              key: 'group', label: '排班分组',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('group', '创建排班分组')}</Space>
                  <Table rowKey="id" size="small" columns={groupCols} dataSource={groups} pagination={false}
                    locale={{ emptyText: '还没有排班分组——出勤时间/空间类似的员工可统一排班' }} />
                </>
              ),
            },
            {
              key: 'makeup', label: '补卡规则',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('makeup', '创建补卡规则')}</Space>
                  <Table rowKey="id" size="small" columns={makeupCols} dataSource={makeupRules} pagination={false}
                    locale={{ emptyText: '还没有补卡规则——默认规则兜底，多规则按适用范围优先级匹配' }} />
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
                </>
              ),
            },
            {
              key: 'alert', label: '异常提醒',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('alert', '创建提醒规则')}</Space>
                  <Table rowKey="id" size="small" columns={alertCols} dataSource={alertRules} pagination={false}
                    locale={{ emptyText: '还没有异常提醒规则——可定时提醒员工/直属领导/部门负责人/排班专员' }} />
                </>
              ),
            },
            {
              key: 'compliance', label: '排班合规',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('compliance', '创建合规规则')}</Space>
                  <Table rowKey="id" size="small" columns={compCols} dataSource={compliances} pagination={false}
                    locale={{ emptyText: '还没有排班合规规则——可限制排班修改窗口与工时预警' }} />
                </>
              ),
            },
            {
              key: 'exempt', label: '考勤豁免',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>{addBtn('exempt', '添加豁免')}</Space>
                  <Table rowKey="id" size="small" columns={exemptCols} dataSource={exempts} pagination={false}
                    locale={{ emptyText: '暂无豁免——不参与考勤的员工/部门在此设置（无需打卡、不统计异常）' }} />
                </>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title={`${editingId != null ? '编辑' : '创建'}${modalTitle[modalType ?? ''] ?? ''}`}
        open={modalType !== null}
        onOk={() => void submit()}
        onCancel={closeModal}
        confirmLoading={saving}
        okText="保存"
        destroyOnClose
        width={560}
      >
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
              <Form.Item name="rest_shift_id" label="休班次"
                extra="遇法定节假日/休息日自动排该班次（可选）">
                <Select allowClear placeholder="不指定"
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="sync_legal_holiday" label="遇法定节假日自动排休" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="is_default" label="设为默认日历" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'punch' && (
            <>
              <Form.Item name="name" label="方案名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 总部办公地点" />
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(p, c2) => p.kind !== c2.kind}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="kind" label="考勤方式" rules={[{ required: true }]}>
                      <Select options={[
                        { value: 'location', label: '地点考勤' },
                        { value: 'wifi', label: 'WiFi考勤' },
                        { value: 'machine', label: '考勤机' },
                        { value: 'self', label: '自主签到' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('kind') === 'location' && (
                      <>
                        <Form.Item name="latitude" label="纬度"
                          extra="地图选点坐标，如 31.2304（上海）">
                          <InputNumber min={-90} max={90} step={0.000001} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item name="longitude" label="经度">
                          <InputNumber min={-180} max={180} step={0.000001} style={{ width: '100%' }} />
                        </Form.Item>
                        <Form.Item name="radius_meters" label="打卡半径（米）">
                          <InputNumber min={10} max={10000} style={{ width: '100%' }} />
                        </Form.Item>
                      </>
                    )}
                    {getFieldValue('kind') === 'wifi' && (
                      <>
                        <Form.Item name="wifi_name" label="WiFi名称"><Input /></Form.Item>
                        <Form.Item name="wifi_mac" label="MAC地址"><Input /></Form.Item>
                      </>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="is_default" label="设为默认方案" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="enabled" label="启用" valuePropName="checked">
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
                  options={calendars.map((c) => ({ value: c.id, label: c.name }))} />
              </Form.Item>
              <Form.Item name="shift_ids" label="可用班次"
                extra="留空 = 不限制（全部班次可用）">
                <Select mode="multiple" placeholder="留空为全部班次"
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="default_shift_id" label="默认班次">
                <Select allowClear placeholder="不指定"
                  options={shifts.map((s) => ({ value: s.id, label: s.name }))} />
              </Form.Item>
              <Form.Item name="punch_method_ids" label="打卡方式"
                extra="留空 = 使用全部打卡方案">
                <Select mode="multiple" placeholder="留空为全部方案"
                  options={punchMethods.map((p) => ({ value: p.id, label: p.name }))} />
              </Form.Item>
              <Form.Item name="specialist_user_id" label="排班专员"
                extra="留空 = HR 负责该分组排班">
                <Select allowClear showSearch optionFilterProp="label"
                  options={specialists.map((s) => ({ value: s.user_id, label: s.name }))} />
              </Form.Item>
              {scopeFields(['department', 'employee'])}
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
              <Form.Item name="require_reason" label="补卡原因必填" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="reasons" label="可选补卡原因（逗号分隔）">
                <Input placeholder="忘打卡,打卡机故障,外勤" />
              </Form.Item>
              <Form.Item name="monthly_limit" label="每月补卡次数上限" extra="0 = 不限">
                <InputNumber min={0} max={99} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="daily_limit" label="每日补卡次数上限" extra="0 = 不限">
                <InputNumber min={0} max={99} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="defer_days_limit" label="仅允许补 N 天内的卡" extra="0 = 不限">
                <InputNumber min={0} max={365} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="work_time_only" label="仅允许补工作时间内的卡" valuePropName="checked">
                <Switch />
              </Form.Item>
              {scopeFields(['department', 'employee'])}
              <Form.Item name="is_default" label="设为兜底规则" valuePropName="checked"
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
                    <Form.Item name="lock_mode" label="月报锁定方式">
                      <Select options={[
                        { value: 'manual', label: '手动锁定' },
                        { value: 'auto', label: '自动锁定' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('lock_mode') === 'auto' && (
                      <Form.Item name="auto_lock_days" label="周期结束后 N 天自动锁定">
                        <InputNumber min={1} max={60} style={{ width: '100%' }} />
                      </Form.Item>
                    )}
                  </>
                )}
              </Form.Item>
              <Form.Item name="require_confirm" label="月报需员工确认" valuePropName="checked">
                <Switch />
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
              <Form.Item name="scope_type" label="适用范围"
                extra="各周期适用范围不可重叠">
                <Select options={[
                  { value: 'all', label: '全体' },
                  { value: 'department', label: '按部门' },
                  { value: 'position', label: '按职位' },
                  { value: 'employee_type', label: '按员工类型' },
                ]} />
              </Form.Item>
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
              <Form.Item noStyle shouldUpdate={(p, c2) => p.edit_window !== c2.edit_window}>
                {({ getFieldValue }) => (
                  <>
                    <Form.Item name="edit_window" label="排班修改窗口">
                      <Select options={[
                        { value: 'last_month', label: '仅可编辑上月及之后' },
                        { value: 'this_month', label: '仅可编辑本月及之后' },
                        { value: 'next_n_days', label: '仅可编辑 N 天之后' },
                        { value: 'day_of_month', label: '每月 N 号后不可编辑上月' },
                      ]} />
                    </Form.Item>
                    {(getFieldValue('edit_window') === 'next_n_days' || getFieldValue('edit_window') === 'day_of_month') && (
                      <Form.Item name="edit_window_days" label="N（天数）" initialValue={7}>
                        <InputNumber min={0} max={92} style={{ width: '100%' }} />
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
                extra="加班+加班申请合计超过即禁止排班；劳动法建议 36">
                <InputNumber min={0} max={744} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="notify_employee" label="排班变更通知员工本人" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="notify_specialist" label="排班变更通知排班专员" valuePropName="checked">
                <Switch />
              </Form.Item>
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
      </Modal>
    </div>
  )
}
