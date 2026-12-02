import { useCurrentPage } from '../utils/use-current-page'
import { AttendanceAccessProvider, AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess, useAttendanceConfirm } from '../components/AttendanceAccess'
import type { CurrentUser } from '../api/client'
/**
 * 班次设置页（W12 反馈⑩ 独立配置入口；W13 反馈① 时间化录入；
 * W14 反馈①② 休息时段录入 + 归属日说明 + 界面重排 + 编辑/启用）。
 *
 * W14 变化：
 * - 新增班次与编辑共用一个 Modal（编码创建后锁定）
 * - 休息时段直接用时间选择（起止 HH:MM），支持「计入工时」说明
 * - 归属日说明清晰化：上班=当天出发的日期；下班跨天（如夜班）选「后一天」
 * - 表单分区：基础信息 / 上下班时间 / 休息时段 / 打卡容差
 * - 列表：已停用班次可一键启用
 */
import { AttendanceCapabilityNotice } from '../components/AttendanceCapabilityNotice'
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, Col, Divider, Form, Input, InputNumber,
  Radio, Row, Select, Space, Switch, Table, Tag, Tooltip, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { schedulingApi, type Shift, type ShiftWarningCheck } from '../api/scheduling'
import { ShiftScheduleWarnings } from '../components/ShiftScheduleWarnings'
import { formatDuration } from '../utils/attendance'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

const KIND_LABEL: Record<string, string> = {
  fixed: '固定', flexible: '弹性', free: '不定时', rest: '休',
}

const DAY_OFFSET_OPTIONS = [
  { value: 0, label: '当天（默认）' },
  { value: 1, label: '后一天（跨天班次）' },
]

const OFFSET_LABEL: Record<number, string> = { 0: '当天', 1: '后一天', [-1]: '前一天' }

/** "HH:MM" → 分钟数（相对当日 00:00） */
function minutesOfTime(t: string): number {
  const parts = String(t).split(':')
  const h = Number(parts[0] ?? 0)
  const m = Number(parts[1] ?? 0)
  return h * 60 + m
}

/**
 * (归属日偏移, HH:MM) → 引擎分钟数。
 * 当天 = HH:MM 原值；后一天 = +1440（>1440 表达跨日，引擎已支持）。
 */
function toEngineMinute(offset: number, t: string): number {
  const base = minutesOfTime(t)
  if (offset === 1) return base + 1440
  return base
}

export default function ShiftSettingsPage({ user }: { user?: CurrentUser | null }) {
  return <AttendanceAccessProvider user={user}><ShiftSettingsPageContent /></AttendanceAccessProvider>
}

function ShiftSettingsPageContent() {
  const isCurrentPage = useCurrentPage()
  const access = useAttendanceAccess()
  const [shifts, setShifts] = useState<Shift[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<Shift | null>(null)
  const [warningResult, setWarningResult] = useState<{ operation: string; check?: ShiftWarningCheck | null } | null>(null)
  const [form] = Form.useForm()
  const shiftKind = Form.useWatch('shift_kind', form)
  const punchRequired = Form.useWatch('punch_required', form)
  const { message: toast } = App.useApp()
  const modal = useAttendanceConfirm()

  const load = useCallback(async () => {
    setWarningResult(null)
    setLoading(true)
    setError(null)
    try {
      setShifts(await schedulingApi.listShifts())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  /** 引擎分钟 → 表单值（HH:MM + 归属日） */
  const fromEngine = (minute: number | undefined | null): { time: string; offset: number } => {
    const m = minute ?? 0
    if (m >= 1440) return { time: fmtHM(m - 1440), offset: 1 }
    return { time: fmtHM(m), offset: 0 }
  }

  const fmtHM = (m: number): string => {
    const mm = ((m % 1440) + 1440) % 1440
    return `${String(Math.floor(mm / 60)).padStart(2, '0')}:${String(mm % 60).padStart(2, '0')}`
  }

  const openCreate = () => {
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({
      shift_kind: 'fixed', punch_required: true,
      start_time: '09:00', start_offset: 0,
      end_time: '18:00', end_offset: 0,
      has_break: true,
      break_start_time: '12:00', break_end_time: '13:00',
      late_tolerance_minutes: 0,
      early_tolerance_minutes: 0,
    })
    setModalOpen(true)
  }

  const openEdit = (s: Shift) => {
    setEditing(s)
    form.resetFields()
    const st = fromEngine(s.start_minute)
    const et = fromEngine(s.end_minute)
    const hasBreak = s.break_start_minute !== null && s.break_end_minute !== null
    form.setFieldsValue({
      code: s.code, name: s.name, shift_kind: s.shift_kind ?? 'fixed',
      flexible_minutes: s.flexible_minutes ?? 0,
      punch_required: s.punch_required ?? true,
      start_time: st.time, start_offset: s.start_day_offset ?? st.offset,
      end_time: et.time, end_offset: Math.max(s.end_day_offset ?? 0, et.offset),
      has_break: hasBreak,
      break_start_time: hasBreak ? fmtHM(s.break_start_minute ?? 0) : '12:00',
      break_end_time: hasBreak ? fmtHM(s.break_end_minute ?? 0) : '13:00',
      late_tolerance_minutes: s.late_tolerance_minutes,
      early_tolerance_minutes: s.early_tolerance_minutes,
    })
    setModalOpen(true)
  }

  const submitShift = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
    if (!access.can('write')) return
    setWarningResult(null)
    setBusy(true)
    try {
      const startOffset = Number(values.start_offset ?? 0)
      const endOffset = Number(values.end_offset ?? 0)
      const startTime = String(values.start_time ?? '09:00')
      const endTime = String(values.end_time ?? '18:00')
      const kind = String(values.shift_kind ?? 'fixed')
      // 休息时段（W14 反馈①）：勾选后按起止时间录入
      const hasBreak = !!values.has_break
      const breakStart = hasBreak && values.break_start_time ? toEngineMinute(0, String(values.break_start_time)) : null
      const breakEnd = hasBreak && values.break_end_time ? toEngineMinute(0, String(values.break_end_time)) : null

      const body = {
        code: String(values.code),
        name: String(values.name),
        start_minute: toEngineMinute(startOffset, startTime),
        end_minute: toEngineMinute(endOffset, endTime),
        start_day_offset: startOffset,
        end_day_offset: endOffset,
        break_start_minute: breakStart,
        break_end_minute: breakEnd,
        late_tolerance_minutes: Number(values.late_tolerance_minutes ?? editing?.late_tolerance_minutes ?? 0),
        early_tolerance_minutes: Number(values.early_tolerance_minutes ?? editing?.early_tolerance_minutes ?? 0),
        shift_kind: kind,
        punch_required: kind === 'rest' || values.punch_required !== false,
        flexible_minutes: kind === 'flexible' ? Number(values.flexible_minutes ?? 0) : 0,
        segments: editing?.segments ?? null,
      }
      const res = editing
        ? await schedulingApi.updateShift(editing.id, body)
        : await schedulingApi.createShift(body)
      toast.success(editing ? `班次「${res.name}」已保存` : '班次已创建')
      setModalOpen(false)
      setEditing(null)
      form.resetFields()
      await load()
      if (editing) setWarningResult({ operation: `班次「${res.name}」已保存`, check: res.schedule_warning_check })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存班次失败')
    } finally {
      setBusy(false)
    }
  }

  const disableShift = (s: Shift) => {
    modal.confirm({
      title: `停用班次「${s.name}」？`,
      content: '停用后不能再排新班。原排班和考勤结果保留，但计算依据需要重新核对；请先为原排班更换有效班次。',
      okText: '停用',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        setWarningResult(null)
        setBusy(true)
        try {
          const res = await schedulingApi.deleteShift(s.id)
          toast.success('已停用')
          await load()
          setWarningResult({ operation: `班次「${s.name}」已停用`, check: res.schedule_warning_check })
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '停用失败')
        } finally {
          setBusy(false)
        }
      },
    })
  }

  const enableShift = async (s: Shift) => {
    setWarningResult(null)
    setBusy(true)
    try {
      const res = await schedulingApi.enableShift(s.id)
      toast.success(res.message)
      await load()
      setWarningResult({ operation: `班次「${s.name}」已启用`, check: res.schedule_warning_check })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '启用失败')
    } finally {
      setBusy(false)
    }
  }

  const columns: ColumnsType<Shift> = [
    {
      title: '班次', key: 'shift', width: 200, fixed: 'left',
      render: (_, r: Shift) => (
        <Space direction="vertical" size={0}>
          <Space size={6}>
            <Text strong>{r.name}</Text>
            <Tag color={r.shift_kind === 'fixed' ? 'default' : 'blue'}>
              {KIND_LABEL[r.shift_kind ?? 'fixed'] ?? r.shift_kind}
            </Tag>
            {r.punch_required === false && r.shift_kind !== 'rest' && <Tag>无需打卡</Tag>}
          </Space>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.code}</Text>
        </Space>
      ),
    },
    {
      title: '工作时间', key: 'time', width: 230,
      render: (_, r: Shift) => {
        const st = fromEngine(r.start_minute)
        const et = fromEngine(r.end_minute)
        return (
          <Space size={6}>
            <span>{st.time}<Text type="secondary" style={{ fontSize: 11 }}> 上班</Text></span>
            <Text type="secondary">→</Text>
            <span>{et.time}<Text type="secondary" style={{ fontSize: 11 }}> 下班</Text></span>
            {(r.start_day_offset ?? 0) !== 0 && <Tag style={{ margin: 0 }}>{OFFSET_LABEL[r.start_day_offset ?? 0]}</Tag>}
            {(r.end_day_offset ?? 0) !== 0 && <Tag style={{ margin: 0 }}>{OFFSET_LABEL[r.end_day_offset ?? 0]}</Tag>}
          </Space>
        )
      },
    },
    {
      title: '休息时段', key: 'break', width: 150,
      render: (_, r: Shift) =>
        r.break_start_minute !== null && r.break_end_minute !== null ? (
          <Tooltip title="休息时段不计入标准工时">
            <span>{fmtHM(r.break_start_minute)} – {fmtHM(r.break_end_minute)}</span>
          </Tooltip>
        ) : (
          <Text type="secondary">无</Text>
        ),
    },
    {
      title: '标准工时', dataIndex: 'standard_minutes', width: 90,
      render: (v: number) => <Text strong>{formatDuration(v)}</Text>,
    },
    {
      title: '迟到/早退容忍', key: 'tol', width: 120,
      render: (_, r: Shift) => r.shift_kind === 'free' || r.shift_kind === 'rest' || r.punch_required === false
        ? '不判断' : `${r.late_tolerance_minutes} / ${r.early_tolerance_minutes} 分`,
    },
    {
      title: '状态', dataIndex: 'status', width: 80,
      render: (s: string) =>
        s === 'active' ? <Tag color="green">启用</Tag> : <Tag color="default">已停用</Tag>,
    },
    {
      title: '操作', key: 'act', width: 170, fixed: 'right',
      render: (_, r: Shift) =>
        r.status === 'active' ? (
          <Space size={0}>
            <AttendanceWriteButton size="small" type="link" disabled={busy} onClick={() => openEdit(r)}>编辑</AttendanceWriteButton>
            <AttendanceWriteButton size="small" type="link" danger disabled={busy} onClick={() => disableShift(r)}>停用</AttendanceWriteButton>
          </Space>
        ) : (
          <Space size={0}>
            <AttendanceWriteButton size="small" type="link" disabled={busy} onClick={() => void enableShift(r)}>启用</AttendanceWriteButton>
          </Space>
        ),
    },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="班次设置"
        description="设置上下班时间、休息时段和打卡要求。修改班次后，可在考勤工作台重新计算未锁定的考勤。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} disabled={busy} onClick={load}>刷新</Button>
            <AttendanceWriteButton type="primary" icon={<PlusOutlined />} disabled={busy} onClick={openCreate}>
              新增班次
            </AttendanceWriteButton>
          </Space>
        }
      />
      <AttendanceCapabilityNotice capabilityKey="shift" />
      {warningResult && <ShiftScheduleWarnings result={warningResult} />}
      <Card>
        {loading ? (
          <LoadingSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={load} />
        ) : (
          <Table
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={shifts}
            pagination={false}
            locale={{ emptyText: '尚未配置班次——未配置班次时无法计算迟到、早退与加班' }}
          />
        )}
      </Card>

      <AttendanceWriteModal
        title={editing ? `编辑班次：${editing.name}` : '新增班次'}
        open={modalOpen}
        onCancel={() => { setModalOpen(false); setEditing(null) }}
        onOk={() => form.submit()}
        confirmLoading={busy}
        okText={editing ? '保存' : '创建'}
        width={680}
        destroyOnClose
      >
        <AttendanceCapabilityNotice capabilityKey="shift" />
        {!!editing?.segments?.length && <Alert type="info" showIcon style={{ marginBottom: 16 }}
          message="该班次使用多班段，原班段会保留。" description="本窗口可改名称和容忍时间；上下班及休息时间不能在这里替换多班段，请联系管理员核对。" />}
        <Form form={form} layout="vertical" onFinish={submitShift}>
          <Divider orientation="left" plain style={{ fontSize: 13, margin: '8px 0 12px' }}>
            基础信息
          </Divider>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item
                name="code"
                label="班次编码"
                rules={[{ required: true, message: '请输入班次编码' }]}
                extra={editing ? '编码不可修改' : '唯一标识，创建后不可改'}
              >
                <Input placeholder="如 DAY / NIGHT" maxLength={32} disabled={!!editing} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="name"
                label="班次名称"
                rules={[{ required: true, message: '请输入班次名称' }]}
              >
                <Input placeholder="如 常日班" maxLength={64} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="shift_kind" label="班次类型"
                extra="固定班按约定时间上下班。弹性班允许顺延下班时间。不定时班按成对打卡计算，扣除固定休息时间。">
                <Select
                  options={[
                    { value: 'fixed', label: '固定班次' },
                    { value: 'flexible', label: '弹性班次' },
                    { value: 'free', label: '不定时班次' },
                    { value: 'rest', label: '休息班次' },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          {shiftKind !== 'rest' && (
            <Form.Item name="punch_required" label="上下班是否需要打卡" initialValue={true}
              extra={punchRequired === false
                ? '系统按排班的上下班时间计算出勤。请假按原规则扣除。员工申请加班需要打卡时，仍需实际打卡。'
                : shiftKind === 'free'
                  ? '按实际打卡时段计算出勤，不判迟到和早退。缺少上班卡或下班卡时需要补卡。'
                  : '按员工的实际打卡核对出勤。'}>
              <Radio.Group options={[{ value: true, label: '需要打卡' }, { value: false, label: '不需要打卡' }]} />
            </Form.Item>
          )}
          <Form.Item noStyle shouldUpdate={(p, c) => p.shift_kind !== c.shift_kind}>
            {({ getFieldValue }) =>
              getFieldValue('shift_kind') === 'flexible' ? (
                <Form.Item name="flexible_minutes" label="允许延后到岗" initialValue={60} rules={[{ required: true, message: '请填写允许延后到岗的分钟数' }]}
                  extra="例如 9:00 上班，允许晚到 60 分钟。9:30 到岗，当天下班顺延半小时；10:30 到岗，记迟到半小时，下班顺延一个半小时。午休时间照常。">
                  <InputNumber min={1} max={480} style={{ width: 200 }} addonAfter="分" />
                </Form.Item>
              ) : null
            }
          </Form.Item>

          <Divider orientation="left" plain style={{ fontSize: 13, margin: '8px 0 12px' }}>
            上下班时间
          </Divider>
          <Row gutter={12}>
            <Col span={7}>
              <Form.Item
                name="start_time"
                label="上班时间"
                rules={[
                  { required: true, message: '请选择上班时间' },
                  { pattern: /^([01]\d|2[0-3]):[0-5]\d$/, message: '格式 HH:MM' },
                ]}
              >
                <Input disabled={!!editing?.segments?.length} type="time" step={60} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={5}>
              <Form.Item name="start_offset" label="上班属于"
                initialValue={0}
                tooltip="上班打卡按哪一天计算。一般选「当天」；只有跨天班次且上班在前一天时才需要改。">
                <Select disabled={!!editing?.segments?.length} options={DAY_OFFSET_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={7}>
              <Form.Item
                name="end_time"
                label="下班时间"
                rules={[
                  { required: true, message: '请选择下班时间' },
                  { pattern: /^([01]\d|2[0-3]):[0-5]\d$/, message: '格式 HH:MM' },
                ]}
              >
                <Input disabled={!!editing?.segments?.length} type="time" step={60} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={5}>
              <Form.Item name="end_offset" label="下班属于"
                initialValue={0}
                tooltip="下班打卡按哪一天计算。夜班等跨天班次（如 22:00–06:00）请选「后一天」。">
                <Select disabled={!!editing?.segments?.length} options={DAY_OFFSET_OPTIONS} />
              </Form.Item>
            </Col>
          </Row>

          <Divider orientation="left" plain style={{ fontSize: 13, margin: '8px 0 12px' }}>
            休息时段
          </Divider>
          <Form.Item name="has_break" label="班次中有休息时段（如午休）" valuePropName="checked"
            initialValue={true}
            extra="休息时段不计入标准工时，也不会算作出勤">
            <Switch disabled={!!editing?.segments?.length} checkedChildren="有休息" unCheckedChildren="无休息" />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(p, c) => p.has_break !== c.has_break}>
            {({ getFieldValue }) =>
              getFieldValue('has_break') ? (
                <Row gutter={12}>
                  <Col span={8}>
                    <Form.Item name="break_start_time" label="休息开始"
                      rules={[{ required: true, message: '请选择休息开始时间' }]}>
                      <Input disabled={!!editing?.segments?.length} type="time" step={60} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="break_end_time" label="休息结束"
                      rules={[{ required: true, message: '请选择休息结束时间' }]}>
                      <Input disabled={!!editing?.segments?.length} type="time" step={60} style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Alert
                      type="info" showIcon style={{ marginTop: 4 }}
                      message="例：12:00–13:00 午休 1 小时"
                    />
                  </Col>
                </Row>
              ) : null
            }
          </Form.Item>

          {shiftKind !== 'free' && shiftKind !== 'rest' && punchRequired !== false && <>
          <Divider orientation="left" plain style={{ fontSize: 13, margin: '8px 0 12px' }}>
            迟到和早退的宽限时间
          </Divider>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="late_tolerance_minutes" label="迟到容忍（分钟）" initialValue={0}
                extra="迟到不超过该分钟数不记异常">
                <InputNumber min={0} max={240} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="early_tolerance_minutes" label="早退容忍（分钟）" initialValue={0}
                extra="早退不超过该分钟数不记异常">
                <InputNumber min={0} max={240} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          </>}
          <Alert
            type="info" showIcon
            message="标准工时 = 上班到下班之间的时长 − 休息时段。夜班（如 22:00–06:00）把「下班属于」选为「后一天」即可。"
          />
        </Form>
      </AttendanceWriteModal>
    </div>
  )
}
