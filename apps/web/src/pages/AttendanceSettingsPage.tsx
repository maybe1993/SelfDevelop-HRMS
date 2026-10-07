/**
 * 考勤设置页（W15：复刻 iHR360「考勤设置」入口页——全部规则配置的多 Tab 汇总）。
 *
 * 8 组配置：工作日历 / 排班分组 / 打卡方式 / 补卡规则 / 考勤周期 /
 * 异常提醒 / 排班合规 / 考勤豁免。
 * 后端契约：/v1/attendance/settings/*（attendance_settings.py）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Switch,
  Table, Tabs, Tag,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '../api/client'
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
  radius_meters: number | null; wifi_name: string | null
  is_default: boolean; enabled: boolean
}
interface GroupRow {
  id: number; name: string; calendar_id: number | null
  default_shift_id: number | null; specialist_user_id: number | null
  scope_type: string; scope_values: number[] | null; status: string
}
interface MakeupRuleRow {
  id: number; name: string; is_default: boolean; allow_makeup: boolean
  require_reason: boolean; reasons: string[] | null; belong_mode: string
  monthly_limit: number; daily_limit: number; defer_days_limit: number
  work_time_only: boolean; status: string
}
interface PeriodRow {
  id: number; name: string; start_day: number; end_day: number
  cross_month: boolean; lock_mode: string; require_confirm: boolean
  lock_restrict: boolean; is_default: boolean; status: string
}
interface AlertRuleRow {
  id: number; target: string; cycle: string; weekdays: string | null
  month_day?: number | null; scope: string; channels: string; enabled: boolean
}
interface ComplianceRow {
  id: number; name: string; edit_window: string
  weekly_warn_hours: number | null; ot_block_hours: number | null; status: string
}
interface ExemptRow {
  id: number; target_type: string; target_id: number
  target_name: string | null; reason: string | null
}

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

const settingsApi = {
  calendars: () => api.get<WorkCalendarRow[]>('/v1/attendance/settings/calendars'),
  createCalendar: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/calendars', body),
  updateCalendar: (id: number, body: object) => api.put<{ id: number; message: string }>(`/v1/attendance/settings/calendars/${id}`, body),
  punchMethods: () => api.get<PunchMethodRow[]>('/v1/attendance/settings/punch-methods'),
  createPunchMethod: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/punch-methods', body),
  groups: () => api.get<GroupRow[]>('/v1/attendance/settings/groups'),
  makeupRules: () => api.get<MakeupRuleRow[]>('/v1/attendance/settings/makeup-rules'),
  createMakeupRule: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/makeup-rules', body),
  periods: () => api.get<PeriodRow[]>('/v1/attendance/settings/periods'),
  createPeriod: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/periods', body),
  alertRules: () => api.get<AlertRuleRow[]>('/v1/attendance/settings/alert-rules'),
  createAlertRule: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/alert-rules', body),
  compliances: () => api.get<ComplianceRow[]>('/v1/attendance/settings/compliances'),
  createCompliance: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/compliances', body),
  exempts: () => api.get<ExemptRow[]>('/v1/attendance/settings/exempts'),
  createExempt: (body: object) => api.post<{ id: number; message: string }>('/v1/attendance/settings/exempts', body),
  deleteExempt: (id: number) => api.delete<{ message: string }>(`/v1/attendance/settings/exempts/${id}`),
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

  // Modal 状态：'calendar' | 'punch' | 'makeup' | 'period' | 'alert' | 'compliance' | 'exempt' | null
  const [modalType, setModalType] = useState<string | null>(null)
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

  const openModal = (type: string) => { form.resetFields(); setModalType(type) }
  const closeModal = () => { form.resetFields(); setModalType(null) }

  const submit = async () => {
    try {
      const v = await form.validateFields()
      let res: { message: string }
      if (modalType === 'calendar') {
        res = await settingsApi.createCalendar({
          name: v.name, rest_kind: v.rest_kind,
          rest_weekdays: v.rest_kind === 'weekly' ? v.rest_weekdays ?? '5,6' : null,
          rest_month_days: v.rest_kind === 'monthly' ? v.rest_month_days ?? '1,15' : null,
          sync_legal_holiday: !!v.sync_legal_holiday, is_default: !!v.is_default,
        })
      } else if (modalType === 'punch') {
        res = await settingsApi.createPunchMethod({
          name: v.name, kind: v.kind, radius_meters: v.radius_meters ?? null,
          wifi_name: v.wifi_name ?? null, wifi_mac: v.wifi_mac ?? null, enabled: true,
        })
      } else if (modalType === 'makeup') {
        res = await settingsApi.createMakeupRule({
          name: v.name, allow_makeup: true, require_reason: !!v.require_reason,
          reasons: v.reasons ? v.reasons.split(/[,，]/).map((s: string) => s.trim()).filter(Boolean) : null,
          monthly_limit: v.monthly_limit ?? 0, defer_days_limit: v.defer_days_limit ?? 0,
        })
      } else if (modalType === 'period') {
        res = await settingsApi.createPeriod({
          name: v.name, start_day: v.start_day, end_day: v.end_day,
          cross_month: v.end_day > 31, lock_mode: v.lock_mode,
          require_confirm: !!v.require_confirm, is_default: false,
        })
      } else if (modalType === 'alert') {
        res = await settingsApi.createAlertRule({
          target: v.target, cycle: v.cycle,
          weekdays: v.cycle === 'week' ? v.weekdays ?? '1,5' : null,
          scope: v.scope, channels: 'app', enabled: true,
        })
      } else if (modalType === 'compliance') {
        res = await settingsApi.createCompliance({
          name: v.name, edit_window: v.edit_window,
          weekly_warn_hours: v.weekly_warn_hours ?? null,
          ot_block_hours: v.ot_block_hours ?? null,
          notify_employee: !!v.notify_employee,
        })
      } else if (modalType === 'exempt') {
        res = await settingsApi.createExempt({
          target_type: v.target_type, target_id: Number(v.target_id), reason: v.reason ?? null,
        })
      } else {
        return
      }
      toast.success(res.message)
      closeModal()
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    }
  }

  const removeExempt = (id: number) => {
    void settingsApi.deleteExempt(id).then(() => { toast.success('已移除'); return load() })
      .catch((e) => toast.error(e instanceof Error ? e.message : '操作失败'))
  }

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
  ]

  const punchCols: ColumnsType<PunchMethodRow> = [
    { title: '方案名称', dataIndex: 'name', width: 180 },
    { title: '考勤方式', dataIndex: 'kind', width: 120,
      render: (v: string) => PUNCH_KIND[v] ?? v },
    { title: '打卡半径', dataIndex: 'radius_meters', width: 120,
      render: (v: number | null) => (v ? `${v} 米` : '—') },
    { title: 'WiFi', dataIndex: 'wifi_name', width: 160,
      render: (v: string | null) => v ?? '—' },
    { title: '状态', dataIndex: 'enabled', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
  ]

  const groupCols: ColumnsType<GroupRow> = [
    { title: '分组名称', dataIndex: 'name', width: 180 },
    { title: '工作日历', dataIndex: 'calendar_id', width: 140,
      render: (v: number | null) => calendars.find((c) => c.id === v)?.name ?? '—' },
    { title: '适用范围', dataIndex: 'scope_type', width: 130,
      render: (v: string) => ({ employee: '指定员工', position: '指定职位', department: '按部门' }[v] ?? v) },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
  ]

  const makeupCols: ColumnsType<MakeupRuleRow> = [
    { title: '规则名称', dataIndex: 'name', width: 170 },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">兜底</Tag> : '') },
    { title: '补卡归属', dataIndex: 'belong_mode', width: 120,
      render: (v: string) => ({ schedule_day: '排班日', natural_day: '自然日' }[v] ?? v) },
    { title: '原因必填', dataIndex: 'require_reason', width: 100,
      render: (v: boolean) => (v ? <Tag color="green">是</Tag> : <Tag>否</Tag>) },
    { title: '补卡原因', dataIndex: 'reasons', width: 240,
      render: (v: string[] | null) => (v && v.length > 0 ? v.join('、') : '—') },
    { title: '每月限', dataIndex: 'monthly_limit', width: 90, align: 'right',
      render: (v: number) => (v ? `${v} 次` : '不限') },
    { title: '补请限', dataIndex: 'defer_days_limit', width: 100, align: 'right',
      render: (v: number) => (v ? `${v} 天内` : '不限') },
  ]

  const periodCols: ColumnsType<PeriodRow> = [
    { title: '周期名称', dataIndex: 'name', width: 160 },
    { title: '起止', key: 'range', width: 180,
      render: (_, r) => `每月${r.start_day}号 至 ${r.end_day > 31 ? `次月${r.end_day - 31}号` : `${r.end_day}号`}` },
    { title: '月报锁定', dataIndex: 'lock_mode', width: 110,
      render: (v: string) => (v === 'auto' ? <Tag color="orange">自动锁定</Tag> : <Tag>手动锁定</Tag>) },
    { title: '员工确认', dataIndex: 'require_confirm', width: 100,
      render: (v: boolean) => (v ? <Tag color="green">需要</Tag> : <Tag>不需要</Tag>) },
    { title: '默认', dataIndex: 'is_default', width: 80,
      render: (v: boolean) => (v ? <Tag color="blue">默认</Tag> : '') },
  ]

  const alertCols: ColumnsType<AlertRuleRow> = [
    { title: '提醒对象', dataIndex: 'target', width: 130,
      render: (v: string) => ALERT_TARGET[v] ?? v },
    { title: '周期', dataIndex: 'cycle', width: 90,
      render: (v: string) => ({ day: '按日', week: '按周', month: '按月' }[v] ?? v) },
    { title: '提醒日', key: 'days', width: 150,
      render: (_, r) => r.cycle === 'week'
        ? (r.weekdays ?? '').split(',').filter(Boolean).map((d) => WEEKDAY_NAMES[Number(d)] ?? d).join('、')
        : r.cycle === 'month' ? `每月 ${r.weekdays ?? r.month_day} 号` : '每天' },
    { title: '提醒范围', dataIndex: 'scope', width: 120,
      render: (v: string) => ALERT_SCOPE[v] ?? v },
    { title: '状态', dataIndex: 'enabled', width: 90,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
  ]

  const compCols: ColumnsType<ComplianceRow> = [
    { title: '规则名称', dataIndex: 'name', width: 170 },
    { title: '排班修改窗口', dataIndex: 'edit_window', width: 200,
      render: (v: string) => EDIT_WINDOW[v] ?? v },
    { title: '每周工时预警', dataIndex: 'weekly_warn_hours', width: 130, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '加班合规上限', dataIndex: 'ot_block_hours', width: 130, align: 'right',
      render: (v: number | null) => (v ? `${v} 小时` : '—') },
    { title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
  ]

  const exemptCols: ColumnsType<ExemptRow> = [
    { title: '类型', dataIndex: 'target_type', width: 100,
      render: (v: string) => (v === 'employee' ? '员工' : '部门') },
    { title: '对象', key: 'target', width: 160,
      render: (_, r) => r.target_name ?? `#${r.target_id}` },
    { title: '原因', dataIndex: 'reason', width: 260,
      render: (v: string | null) => v ?? '—' },
    { title: '操作', key: 'act', width: 90,
      render: (_, r) => (
        <Button size="small" type="link" danger onClick={() => removeExempt(r.id)}>移除</Button>
      ) },
  ]

  const addBtn = (type: string, label: string) => (
    <Button size="small" type="primary" ghost icon={<PlusOutlined />} onClick={() => openModal(type)}>
      {label}
    </Button>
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

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="考勤设置"
        description="对标 i人事 考勤设置：工作日历决定哪天上班休息，排班分组统一排班，补卡/周期/合规/异常提醒按企业制度配置。"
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
                <Table rowKey="id" size="small" columns={groupCols} dataSource={groups} pagination={false}
                  locale={{ emptyText: '还没有排班分组——出勤时间/空间类似的员工可统一排班（分组可经 API 创建，含班次/打卡方式引用）' }} />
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
        title={{
          calendar: '创建工作日历', punch: '创建打卡方案', makeup: '创建补卡规则',
          period: '创建考勤周期', alert: '创建异常提醒规则',
          compliance: '创建排班合规规则', exempt: '添加考勤豁免',
        }[modalType ?? ''] ?? ''}
        open={modalType !== null}
        onOk={() => void submit()}
        onCancel={closeModal}
        okText="保存"
        destroyOnClose
        width={520}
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
                    <Form.Item name="rest_kind" label="类型" initialValue="weekly" rules={[{ required: true }]}>
                      <Select options={[
                        { value: 'weekly', label: '按周休息' },
                        { value: 'monthly', label: '按月休息' },
                        { value: 'none', label: '无固定休息日（轮班）' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('rest_kind') === 'weekly' && (
                      <Form.Item name="rest_weekdays" label="休息日" initialValue={['5', '6']}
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
              <Form.Item name="sync_legal_holiday" label="遇法定节假日自动排休" valuePropName="checked" initialValue={true}>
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
                    <Form.Item name="kind" label="考勤方式" initialValue="location" rules={[{ required: true }]}>
                      <Select options={[
                        { value: 'location', label: '地点考勤' },
                        { value: 'wifi', label: 'WiFi考勤' },
                        { value: 'machine', label: '考勤机' },
                        { value: 'self', label: '自主签到' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('kind') === 'location' && (
                      <Form.Item name="radius_meters" label="打卡半径（米）" initialValue={200}>
                        <InputNumber min={10} max={10000} style={{ width: '100%' }} />
                      </Form.Item>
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
            </>
          )}
          {modalType === 'makeup' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 生产线补卡规则" />
              </Form.Item>
              <Form.Item name="require_reason" label="补卡原因必填" valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="reasons" label="可选补卡原因（逗号分隔）">
                <Input placeholder="忘打卡,打卡机故障,外勤" />
              </Form.Item>
              <Form.Item name="monthly_limit" label="每月补卡次数上限" initialValue={3}
                extra="0 = 不限">
                <InputNumber min={0} max={99} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="defer_days_limit" label="仅允许补 N 天内的卡" initialValue={7}
                extra="0 = 不限">
                <InputNumber min={0} max={365} style={{ width: '100%' }} />
              </Form.Item>
            </>
          )}
          {modalType === 'period' && (
            <>
              <Form.Item name="name" label="周期名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 月度周期（11号至次月10号）" />
              </Form.Item>
              <Form.Item name="start_day" label="开始日" initialValue={1} rules={[{ required: true }]}>
                <InputNumber min={1} max={31} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="end_day" label="结束日" initialValue={31}
                extra=">31 表示次月（如 41 = 次月10号）" rules={[{ required: true }]}>
                <InputNumber min={1} max={62} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="lock_mode" label="月报锁定方式" initialValue="manual">
                <Select options={[
                  { value: 'manual', label: '手动锁定' },
                  { value: 'auto', label: '自动锁定' },
                ]} />
              </Form.Item>
              <Form.Item name="require_confirm" label="月报需员工确认" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'alert' && (
            <>
              <Form.Item name="target" label="提醒对象" initialValue="employee" rules={[{ required: true }]}>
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
                    <Form.Item name="cycle" label="提醒周期" initialValue="week">
                      <Select options={[
                        { value: 'day', label: '按日' },
                        { value: 'week', label: '按周' },
                        { value: 'month', label: '按月' },
                      ]} />
                    </Form.Item>
                    {getFieldValue('cycle') === 'week' && (
                      <Form.Item name="weekdays" label="提醒日" initialValue={['1', '5']}>
                        <Select mode="multiple" options={WEEKDAY_NAMES.map((n, i) => ({ value: String(i), label: n }))} />
                      </Form.Item>
                    )}
                    <Form.Item name="scope" label="提醒范围" initialValue="this_week">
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
            </>
          )}
          {modalType === 'compliance' && (
            <>
              <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                <Input placeholder="如 36小时合规" />
              </Form.Item>
              <Form.Item name="edit_window" label="排班修改窗口" initialValue="this_month">
                <Select options={[
                  { value: 'last_month', label: '仅可编辑上月及之后' },
                  { value: 'this_month', label: '仅可编辑本月及之后' },
                  { value: 'next_n_days', label: '仅可编辑 N 天之后' },
                  { value: 'day_of_month', label: '每月 N 号后不可编辑上月' },
                ]} />
              </Form.Item>
              <Form.Item name="weekly_warn_hours" label="每周排班工时预警（小时）">
                <InputNumber min={0} max={168} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="ot_block_hours" label="周期加班合规上限（小时）"
                extra="加班+加班申请合计超过即禁止排班；劳动法建议 36">
                <InputNumber min={0} max={744} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="notify_employee" label="排班变更通知员工本人" valuePropName="checked">
                <Switch />
              </Form.Item>
            </>
          )}
          {modalType === 'exempt' && (
            <>
              <Form.Item name="target_type" label="类型" initialValue="employee" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'employee', label: '员工' },
                  { value: 'department', label: '部门' },
                ]} />
              </Form.Item>
              <Form.Item name="target_id" label="员工 ID（花名册中查看）" rules={[{ required: true, message: '必填' }]}>
                <InputNumber min={1} style={{ width: '100%' }} />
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
