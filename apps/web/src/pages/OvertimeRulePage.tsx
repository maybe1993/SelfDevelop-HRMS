import { useCurrentPage } from '../utils/use-current-page'
import { AttendanceAccessProvider, AttendanceWriteButton, AttendanceWriteModal, useAttendanceConfirm, useAttendanceAccess } from '../components/AttendanceAccess'
import type { CurrentUser } from '../api/client'
// 原规则可单独保存。是否能用于重算，以启用规则版本时的后台校验为准。
import { RuleVersionPanel } from '../components/RuleVersionPanel'
import { AttendanceCapabilityNotice } from '../components/AttendanceCapabilityNotice'
import { useCallback, useEffect, useRef, useState } from 'react'
import dayjs from 'dayjs'
import {
  Alert, App, Button, Card, Col, DatePicker, Form, Input, InputNumber, Row, Select,
  Space, Switch, Table, Tabs, Tag, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  schedulingApi, type OvertimeRuleRow,
} from '../api/scheduling'
import { attendanceOptionsApi } from '../api/attendanceOptions'
import { loadEmployeeCandidates } from '../api/employeeCandidates'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

const RULE_TYPE: Record<string, { text: string; color: string }> = {
  workday: { text: '工作日延时', color: 'blue' },
  restday: { text: '休息日加班', color: 'orange' },
  holiday: { text: '法定节假日加班', color: 'red' },
}

const PAY_MODE: Record<string, string> = {
  ot_pay: '付加班费',
  compensatory: '转调休',
  both: '旧规则：同时付费和转调休（仅供查阅）',
}

const JUDGE_MODE: Record<string, string> = {
  approval_only: '仅按审批时段',
  approval_n_punch_intersection: '按审批与打卡重合的时段',
  approval_n_punch_min: '审批与打卡时长取较短',
  punch_only: '仅按打卡',
}

const JUDGE_HELP: Record<string, string> = {
  approval_only: '开启审批。合计已批准的加班时段，扣除排班的工作和休息时段。当天计时以审批为依据。',
  approval_n_punch_intersection: '开启审批。只计批准时段与有效打卡重合的部分。工作日扣除排班的工作和休息时段。',
  approval_n_punch_min: '开启审批。审批和有效打卡分别扣除排班的工作和休息时段，各自合计后取较短。两段可以不重合。',
  punch_only: '关闭审批。只用于当天班次和当天打卡，工作日计算超出正常应出勤时长的部分。跨夜请使用需审批的方式。',
}

const BELONG_MODE: Record<string, string> = {
  start_day: '按加班开始日期',
  end_day: '加班结束日归属',
  natural_split: '加班自然日拆分（00:00 切分）',
  nearest_shift: '按「就近班次」归属（±120分钟）',
  nearest_workday_shift: '按「就近工作日班次」归属（±120分钟）',
  workday_first: '优先工作日，再休息日（±120分钟）',
}

const REST_DEDUCT: Record<string, string> = {
  self_decide: '员工自主决定',
  none: '不扣除',
  direct: '直接扣除',
}

const REST_SCOPE: Record<string, string> = {
  shift_segment: '班次关联时间段（班段内）',
  fixed_segment: '固定时间段（班段外）',
  fixed_amount: '按固定时长扣除（满减）',
}

const fmtMin = (v: number | undefined | null): string => {
  if (!v) return '不限'
  return `${(v / 60).toFixed(v % 60 === 0 ? 0 : 1)} 小时`
}

export default function OvertimeRulePage({ user }: { user?: CurrentUser | null }) {
  return <AttendanceAccessProvider user={user}><OvertimeRulePageContent /></AttendanceAccessProvider>
}

function OvertimeRulePageContent() {
  const isCurrentPage = useCurrentPage()
  const access = useAttendanceAccess()
  const canMaintain = access.can('overtimeManage')
  const [rows, setRows] = useState<OvertimeRuleRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<OvertimeRuleRow | null>(null)
  const [activeTab, setActiveTab] = useState('basic')
  // 适用范围候选
  const [departments, setDepartments] = useState<{ id: number; name: string }[]>([])
  const [positions, setPositions] = useState<{ id: number; name: string }[]>([])
  const [employees, setEmployees] = useState<{ id: number; name: string }[]>([])
  const [candidatesReady, setCandidatesReady] = useState(false)
  const [candidateError, setCandidateError] = useState<unknown>(null)
  const candidateSequence = useRef(0)
  const [form] = Form.useForm()
  const { message: toast } = App.useApp()
  const modal = useAttendanceConfirm()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await schedulingApi.overtimeRules())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const loadCandidates = useCallback(async () => {
      if (!canMaintain) return
      const sequence = ++candidateSequence.current
      setCandidatesReady(false); setCandidateError(null)
      setEmployees([]); setDepartments([]); setPositions([])
      try {
        const [choices, r] = await Promise.all([
          attendanceOptionsApi.load(),
          loadEmployeeCandidates(),
        ])
        if (sequence !== candidateSequence.current) return
        setDepartments(choices.departments)
        setPositions(choices.positions)
        setEmployees(r)
        setCandidatesReady(true)
      } catch (e) { if (sequence === candidateSequence.current) setCandidateError(e) }
  }, [canMaintain])
  useEffect(() => { void loadCandidates(); return () => { candidateSequence.current++ } }, [loadCandidates])

  const currentRules = useRef({ rows, loading, error }); currentRules.current = { rows, loading, error }
  const canManageRow = (row: OvertimeRuleRow) => canMaintain && !currentRules.current.loading && !currentRules.current.error
    && currentRules.current.rows.some(x => x.id === row.id && x.can_manage === true)
  useEffect(() => {
    if (editing && !loading && (error || !rows.some(x => x.id === editing.id && x.can_manage === true))) {
      setModalOpen(false); setEditing(null)
    }
  }, [editing, loading, error, rows])

  const openCreate = () => {
    if (!canMaintain || !candidatesReady) return
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({
      rule_type: 'workday', min_minutes: 30, step_minutes: 30,
      judge_mode: 'approval_only', punch_window_start_min: 60, punch_window_end_min: 60,
      overlap_punch_required: false, max_minutes_per_day: 0,
      belong_mode: 'natural_split', fixed_belong_mode: 'schedule_day',
      type_judge: 'schedule_calendar', carry_mode: 'belong_date',
      pay_mode: 'ot_pay', ratio: 1.5, compensatory_ratio: 1, need_approval: true,
      max_minutes_per_month: 2160, max_minutes_per_week: 0,
      min_apply_hours: 0, apply_in_advance_days: 0, apply_max_defer_days: 0,
      show_month_accumulate: false,
      rest_deduct_mode: 'none', rest_when: 'on_calc', rest_deduct_scope: 'shift_segment',
      rest_reduce_full_minutes: 0, rest_reduce_deduct_minutes: 0,
      scope_type: 'department', scope_values: [],
      effective_date: dayjs(),
    })
    setActiveTab('basic')
    setModalOpen(true)
  }

  const openEdit = (r: OvertimeRuleRow) => {
    if (!canManageRow(r) || !candidatesReady) return
    setEditing(r)
    form.resetFields()
    form.setFieldsValue({
      ...r,
      pay_mode: r.pay_mode === 'both' ? undefined : r.pay_mode,
      // 列表行的 round_minutes ↔ 表单字段 step_minutes（编辑时回填，否则计时单位丢失）
      step_minutes: r.step_minutes ?? r.round_minutes,
      effective_date: r.effective_date ? dayjs(r.effective_date) : null,
      rest_fixed_segments: r.rest_fixed_segments ?? [],
    })
    setActiveTab('basic')
    setModalOpen(true)
  }

  const submit = async () => {
    if (!canMaintain || !candidatesReady || (editing && !canManageRow(editing))) return
    try {
      const v = { ...form.getFieldsValue(true), ...await form.validateFields() }
      if (!isCurrentPage() || !canMaintain || !candidatesReady || (editing && !canManageRow(editing))) return
      if (v.pay_mode === 'compensatory' && v.rule_type !== 'restday') { toast.warning('只有休息日加班可以转调休，请改为付加班费。'); setActiveTab('basic'); return }
      if (!['ot_pay', 'compensatory'].includes(v.pay_mode)) {
        setActiveTab('basic')
        toast.warning('请为这条规则选择付加班费或转调休。')
        return
      }
      setBusy(true)
      const body: import('../api/scheduling').OvertimeRuleWriteBody = {
        code: String(v.code),
        name: String(v.name),
        rule_type: String(v.rule_type),
        min_minutes: Number(v.min_minutes),
        round_minutes: Number(v.step_minutes),
        pay_mode: String(v.pay_mode),
        ratio: Number(v.ratio),
        compensatory_ratio: Number(v.compensatory_ratio),
        need_approval: !!v.need_approval,
        max_minutes_per_month: Number(v.max_minutes_per_month ?? 0),
        remark: v.remark ? String(v.remark) : undefined,
        // v2
        scope_type: String(v.scope_type ?? 'department'),
        scope_values: (v.scope_values ?? []).map(Number),
        judge_mode: String(v.judge_mode),
        punch_window_start_min: Number(v.punch_window_start_min ?? 60),
        punch_window_end_min: Number(v.punch_window_end_min ?? 60),
        overlap_punch_required: !!v.overlap_punch_required,
        step_minutes: Number(v.step_minutes ?? 0),
        max_minutes_per_day: Number(v.max_minutes_per_day ?? 0),
        // 未挂载 tab 的字段值为 undefined——其他情况默认值（String(undefined) 会变成 "undefined"）
        belong_mode: String(v.belong_mode ?? 'natural_split'),
        fixed_belong_mode: String(v.fixed_belong_mode ?? 'schedule_day'),
        type_judge: String(v.type_judge ?? 'schedule_calendar'),
        carry_mode: String(v.carry_mode ?? 'belong_date'),
        min_apply_hours: Number(v.min_apply_hours ?? 0),
        apply_in_advance_days: Number(v.apply_in_advance_days ?? 0),
        apply_max_defer_days: Number(v.apply_max_defer_days ?? 0),
        max_minutes_per_week: Number(v.max_minutes_per_week ?? 0),
        show_month_accumulate: !!v.show_month_accumulate,
        rest_deduct_mode: String(v.rest_deduct_mode ?? 'none'),
        rest_when: String(v.rest_when ?? 'on_calc'),
        rest_deduct_scope: String(v.rest_deduct_scope ?? 'shift_segment'),
        rest_fixed_segments: v.rest_fixed_segments?.length ? v.rest_fixed_segments : null,
        rest_reduce_full_minutes: Number(v.rest_reduce_full_minutes ?? 0),
        rest_reduce_deduct_minutes: Number(v.rest_reduce_deduct_minutes ?? 0),
        business_trip_punch_mode: String(v.business_trip_punch_mode ?? 'system_overlap'),
        effective_date: null,
      }
      // DatePicker → 'YYYY-MM-DD'
      if (v.effective_date && typeof v.effective_date === 'object' && 'format' in v.effective_date) {
        body.effective_date = (v.effective_date as { format: (f: string) => string }).format('YYYY-MM-DD')
      }
      const res = editing
        ? await schedulingApi.updateOvertimeRule(editing.id, body)
        : await schedulingApi.createOvertimeRule(body)
      toast.success(res.message)
      setModalOpen(false)
      setEditing(null)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const disable = (r: OvertimeRuleRow) => {
    if (!canManageRow(r)) return
    const confirmedRows = currentRules.current.rows
    modal.confirm({
      title: `停用加班规则「${r.name}」？`,
      content: '将保存为停用状态，保留原设置。已另存的规则存档保持原样；不会自动切换其他规则。',
      okText: '停用', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        if (!isCurrentPage() || !canManageRow(r) || currentRules.current.rows !== confirmedRows) return
        try {
          await schedulingApi.disableOvertimeRule(r.id)
          toast.success('已停用')
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
        }
      },
    }, 'overtimeManage')
  }

  const enable = (r: OvertimeRuleRow) => {
    if (!canManageRow(r) || r.pay_mode === 'both') return
    void schedulingApi.enableOvertimeRule(r.id).then((res) => {
      toast.success(res.message)
      return load()
    }).catch((e) => toast.error(e instanceof Error ? e.message : '操作失败'))
  }

  const scopeText = (r: OvertimeRuleRow): string => {
    const names = (ids: number[] | null | undefined, pool: { id: number; name: string }[]) =>
      (ids ?? []).map((id) => pool.find((x) => x.id === id)?.name ?? `#${id}`).join('、')
    if (r.scope_type === 'employee') {
      const s = names(r.scope_values, employees)
      return s ? `指定员工：${s}` : '指定员工（未选择）'
    }
    if (r.scope_type === 'position') {
      const s = names(r.scope_values, positions)
      return s ? `指定职位：${s}` : '指定职位（未选择）'
    }
    return (r.scope_values ?? []).length > 0
      ? `指定部门：${names(r.scope_values, departments)}`
      : '范围未选择（不能作为规则存档）'
  }

  const columns: ColumnsType<OvertimeRuleRow> = [
    { title: '编码', dataIndex: 'code', width: 100 },
    { title: '名称', dataIndex: 'name', width: 130 },
    { title: '场景', dataIndex: 'rule_type', width: 110,
      render: (t: string) => {
        const m = RULE_TYPE[t] ?? { text: t, color: 'default' }
        return <Tag color={m.color}>{m.text}</Tag>
      } },
    { title: '适用范围', key: 'scope', width: 200,
      render: (_, r) => <Text style={{ fontSize: 12 }}>{scopeText(r)}</Text> },
    { title: '时长判定', dataIndex: 'judge_mode', width: 170,
      render: (m: string | undefined) => <Text style={{ fontSize: 12 }}>{JUDGE_MODE[m ?? 'approval_only'] ?? m}</Text> },
    { title: '起算/计时单位', key: 'step', width: 100, align: 'right',
      render: (_, r) => `${r.min_minutes}/${r.step_minutes ?? r.round_minutes} 分` },
    { title: '归属日', dataIndex: 'belong_mode', width: 170,
      render: (m: string | undefined) => <Text style={{ fontSize: 12 }}>{(BELONG_MODE[m ?? 'natural_split'] ?? m ?? '').split('（')[0]}</Text> },
    { title: '补偿方式', dataIndex: 'pay_mode', width: 110,
      render: (m: string) => PAY_MODE[m] ?? '补偿方式待核对' },
    { title: '倍率/调休', key: 'ratio', width: 95, align: 'right',
      render: (_, r) => r.pay_mode === 'ot_pay' ? `${r.ratio} 倍工资` : r.pay_mode === 'compensatory' ? `1 小时换 ${r.compensatory_ratio} 小时调休` : '旧设置，请核对' },
    { title: '月/周上限', key: 'limit', width: 130, align: 'right',
      render: (_, r) => `${fmtMin(r.max_minutes_per_month)} / ${fmtMin(r.max_minutes_per_week)}` },
    { title: '休息扣除', dataIndex: 'rest_deduct_mode', width: 100,
      render: (m: string | undefined) => REST_DEDUCT[m ?? 'none'] ?? m },
    { title: '计划生效日', dataIndex: 'effective_date', width: 105,
      render: (v: string | null) => v ?? '当日' },
    { title: '状态', dataIndex: 'status', width: 75,
      render: (s: string) => (s === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 140, fixed: 'right',
      render: (_, r) => !canManageRow(r) ? null : r.status === 'active' ? (
        <Space size={0}>
          <AttendanceWriteButton operation="overtimeManage" size="small" type="link" onClick={() => openEdit(r)} disabled={!candidatesReady}>编辑</AttendanceWriteButton>
          <AttendanceWriteButton operation="overtimeManage" size="small" type="link" danger onClick={() => disable(r)}>停用</AttendanceWriteButton>
        </Space>
      ) : (
        <Space size={0}>
          {r.pay_mode !== 'both' && <AttendanceWriteButton operation="overtimeManage" size="small" type="link" onClick={() => enable(r)}>启用</AttendanceWriteButton>}
          <AttendanceWriteButton operation="overtimeManage" size="small" type="link" onClick={() => openEdit(r)} disabled={!candidatesReady}>编辑</AttendanceWriteButton>
        </Space>
      ) },
  ]

  const ruleScene = Form.useWatch('rule_type', form)
  const payMode = Form.useWatch('pay_mode', form)
  const restDeductMode = Form.useWatch('rest_deduct_mode', form)
  const restScope = Form.useWatch('rest_deduct_scope', form)
  const judgeMode = Form.useWatch('judge_mode', form)

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="加班规则"
        description="设置适用人员、加班时长和补偿方式。要用于考勤计算，请在下方保存对应版本并启用。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={() => { void load(); void loadCandidates() }}>刷新</Button>
            <AttendanceWriteButton operation="overtimeManage" type="primary" icon={<PlusOutlined />} onClick={openCreate} disabled={!candidatesReady}>
              新增规则
            </AttendanceWriteButton>
          </Space>
        }
      />
      <AttendanceCapabilityNotice capabilityKey="overtime" />
      {canMaintain && !candidatesReady && (candidateError ? <><Alert type="warning" showIcon message="员工、部门或职位名单未读全，重新加载后才能新增、编辑或核对规则。" /><ErrorState error={candidateError} onRetry={loadCandidates} /></> : <Text>正在读取完整员工、部门和职位名单，请稍候。</Text>)}
      <Card>
        {loading ? (
          <LoadingSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={load} />
        ) : (
          <Table
            rowKey="id"
            size="small"
            scroll={{ x: 1500 }}
            columns={columns}
            dataSource={rows}
            pagination={false}
            locale={{ emptyText: '还没有加班规则；如需维护，请联系考勤管理员' }}
          />
        )}
      </Card>

      {access.can('companyOvertimeManage') ? candidatesReady && <RuleVersionPanel sources={rows.filter(canManageRow)} employees={employees} /> : <Alert type="info" showIcon style={{ marginTop: 16 }}
        message="只有获授权的考勤管理员可以维护公司加班规则存档"
        description="保存规则存档、核对和启停还需全公司人员范围；启停另需考勤重算权限。当前规则仍按可查看、可管理的范围展示。" />}

      <AttendanceWriteModal
        operation="overtimeManage"
        title={editing ? `修改规则：${editing.name}` : '新增加班规则'}
        open={modalOpen && (!editing || canManageRow(editing))}
        onOk={() => void submit()}
        onCancel={() => { setModalOpen(false); setEditing(null) }}
        confirmLoading={busy}
        okButtonProps={{ disabled: !candidatesReady }}
        okText="保存"
        width={720}
        destroyOnClose
      >
        <AttendanceCapabilityNotice capabilityKey="overtime" />
        <Form form={form} layout="vertical" onValuesChange={changed => {
          if (changed.rule_type && changed.rule_type !== 'restday' && form.getFieldValue('pay_mode') === 'compensatory') {
            form.setFieldValue('pay_mode', undefined)
          }
        }}>
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            items={[
              {
                key: 'basic', label: '基本设置',
                children: (
                  <>
                    <Row gutter={12}>
                      <Col span={7}>
                        <Form.Item name="code" label="编码" rules={[{ required: true, pattern: /^[a-z][a-z0-9_]*$/, message: '小写字母开头' }]}
                          extra={editing ? '编码不可修改' : undefined}>
                          <Input placeholder="如 workday_ot" disabled={!!editing} />
                        </Form.Item>
                      </Col>
                      <Col span={9}>
                        <Form.Item name="name" label="规则名称" rules={[{ required: true, message: '必填' }]}>
                          <Input placeholder="如 工作日延时加班" />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name="rule_type" label="适用场景" rules={[{ required: true }]}>
                          <Select options={[
                            { value: 'workday', label: '工作日延时' },
                            { value: 'restday', label: '休息日加班' },
                            { value: 'holiday', label: '法定节假日加班' },
                          ]} />
                        </Form.Item>
                      </Col>
                    </Row>
                    <Row gutter={12}>
                      <Col span={6}>
                        <Form.Item name="scope_type" label="适用范围" extra="核对存档时，先看员工，再看职位，最后看直属部门。用于重算请选择员工。">
                          <Select onChange={() => form.setFieldValue('scope_values', [])} options={[
                            { value: 'department', label: '按部门' },
                            { value: 'position', label: '按职位' },
                            { value: 'employee', label: '按员工' },
                          ]} />
                        </Form.Item>
                      </Col>
                      <Col span={18}>
                        <Form.Item noStyle shouldUpdate={(p, c2) => p.scope_type !== c2.scope_type}>
                          {({ getFieldValue }) => {
                            const st = getFieldValue('scope_type')
                            const opts = st === 'employee' ? employees
                              : st === 'position' ? positions : departments
                            return (
                              <Form.Item name="scope_values" label="范围对象（规则存档必须选择）" extra="另存规则存档前，请明确选择适用对象。" rules={access.can('companyOvertimeManage') ? [] : [{ required: true, type: 'array', min: 1, message: '请选择这条规则适用的员工、职位或直属部门' }]}>
                                <Select
                                  mode="multiple" allowClear showSearch optionFilterProp="label"
                                  placeholder={st === 'employee' ? '选择员工' : st === 'position' ? '选择职位' : '选择直属部门（不含下级）'}
                                  options={opts.map((x) => ({ value: x.id, label: x.name }))}
                                />
                              </Form.Item>
                            )
                          }}
                        </Form.Item>
                      </Col>
                    </Row>
                    <Row gutter={12}>
                      <Col span={6}>
                        <Form.Item name="pay_mode" label="补偿方式" rules={[{ required: true, message: '请选择补偿方式' }]}
                          extra={editing?.pay_mode === 'both' ? '旧规则同时设置了两种补偿。保存前请选定一种。' : '工作日和法定节假日付加班费。休息日可以在加班费和调休中选一种。'}>
                          <Select options={[
                            { value: 'ot_pay', label: '付加班费' },
                            ...(ruleScene === 'restday' ? [{ value: 'compensatory', label: '转调休' }] : []),
                          ]} />
                        </Form.Item>
                      </Col>
                      <Col span={4}>
                        <Form.Item name="ratio" label="加班费倍率" extra="加班费按归属当天生效的倍率计算。启用计时时，工作日、休息日和法定节假日分别至少为 1.5、2 和 3 倍。已锁定工资如需调整，由薪资专员办理。" initialValue={1.5} hidden={payMode !== 'ot_pay'}>
                          <InputNumber min={1} max={10} step={0.1} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={4}>
                        <Form.Item name="compensatory_ratio" label="调休比例" initialValue={1} hidden={payMode !== 'compensatory'}
                          extra="填写每 1 小时加班可换的调休小时数。先启用唯一且允许休息日加班转入的调休假别。">
                          <InputNumber min={0.1} max={10} step={0.1} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={5}>
                        <Form.Item name="carry_mode" label="结转时间" extra="用于重算请选择加班时长归属日。">
                          <Select options={[
                            { value: 'belong_date', label: '加班时长归属日' },
                            { value: 'effective_date', label: '加班时长生效日' },
                            { value: 'apply_start_date', label: '加班申请开始日' },
                            { value: 'update_date', label: '更新日期' },
                          ]} />
                        </Form.Item>
                      </Col>
                      <Col span={5}>
                        <Form.Item name="effective_date" label="计划生效日期"
                          extra="最早可填 3 个月前。规则版本开始日期须在此日或之后。">
                          <DatePicker style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                    </Row>
                    <Form.Item name="need_approval" label="需审批" valuePropName="checked" extra="仅按打卡请关闭审批。其他三种计时方式请开启审批。">
                      <Switch checkedChildren="需审批" unCheckedChildren="无需审批" />
                    </Form.Item>
                  </>
                ),
              },
              {
                key: 'judge', label: '时长判定',
                children: (
                  <>
                    <Row gutter={12}>
                      <Col span={10}>
                        <Form.Item name="judge_mode" label="时长判定方式" rules={[{ required: true }]}
                          extra={JUDGE_HELP[judgeMode ?? 'approval_only'] ?? '请先核对所用的计时方式。'}>
                          <Select options={Object.entries(JUDGE_MODE).map(([value, label]) => ({ value, label }))} />
                        </Form.Item>
                      </Col>
                      <Col span={7}>
                        <Form.Item name="punch_window_start_min" label="加班开始取卡范围(分)"
                          extra="保存用于核对的提前取卡分钟数。启用计时时请填 0。">
                          <InputNumber min={0} max={1440} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={7}>
                        <Form.Item name="punch_window_end_min" label="加班结束取卡范围(分)"
                          extra="保存用于核对的延后取卡分钟数。启用计时时请填 0。">
                          <InputNumber min={0} max={1440} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                    </Row>
                    {judgeMode === 'approval_n_punch_intersection' && (
                      <Form.Item name="overlap_punch_required" label="重叠时段打卡" valuePropName="checked"
                        extra="此项用于核对是否需要单独的加班卡。启用计时时请关闭。">
                        <Switch />
                      </Form.Item>
                    )}
                    <Row gutter={12}>
                      <Col span={6}>
                        <Form.Item name="min_minutes" label="加班最小时长(分)" initialValue={30}
                          extra="不足起算时长不计加班">
                          <InputNumber min={0} max={480} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="step_minutes" label="加班计时单位(分)" initialValue={30}
                          extra="达到起算时长后，按此单位向下取整。例如 50 分钟按 30 分钟为单位，计 30 分钟。">
                          <InputNumber min={0} max={480} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="max_minutes_per_day" label="单日有效时长上限(分)"
                          extra="先按上限截取，再判断是否起算。填 0 表示不限。">
                          <InputNumber min={0} max={1440} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                    </Row>
                  </>
                ),
              },
              {
                key: 'belong', label: '归属日与类型',
                children: (
                  <>
                    <Form.Item name="belong_mode" label="申请加班时长归属日" rules={[{ required: true }]}
                      extra="用于重算请选择按加班开始日期。例如周一 22:00 到周二 02:00 的加班归周一。跨夜请选择需审批的方式，并在考勤设置启用开始日归属方案。请核对相邻日期的排班和打卡。">
                      <Select options={Object.entries(BELONG_MODE).map(([value, label]) => ({ value, label }))} />
                    </Form.Item>
                    <Row gutter={12}>
                      <Col span={8}>
                        <Form.Item name="fixed_belong_mode" label="固定加班归属日" extra="用于重算请选择排班日。">
                          <Select options={[
                            { value: 'schedule_day', label: '排班日（默认）' },
                            { value: 'natural_split', label: '自然日拆分' },
                          ]} />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name="type_judge" label="加班类型判定"
                          extra="用于重算请选择排班日历。系统据此区分工作日、休息日和法定节假日，并使用该场景的补偿方式。">
                          <Select options={[
                            { value: 'self', label: '员工自主判定' },
                            { value: 'schedule_calendar', label: '排班日历' },
                            { value: 'work_calendar', label: '工作日历' },
                          ]} />
                        </Form.Item>
                      </Col>
                    </Row>
                  </>
                ),
              },
              {
                key: 'limit', label: '申请与控制',
                children: (
                  <>
                    <Row gutter={12}>
                      <Col span={6}>
                        <Form.Item name="min_apply_hours" label="限制申请时长≥(小时)"
                          extra="0 = 不限">
                          <InputNumber min={0} max={24} step={0.5} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="apply_in_advance_days" label="至少提前(天)申请"
                          extra="0 = 不限">
                          <InputNumber min={0} max={90} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="apply_max_defer_days" label="至多补请(天)前加班"
                          extra="0 = 不限">
                          <InputNumber min={0} max={365} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                    </Row>
                    <Row gutter={12}>
                      <Col span={6}>
                        <Form.Item name="max_minutes_per_month" label="每月加班上限(分)" initialValue={2160}
                          tooltip="启用计时且须审批的规则按自然月检查。提交和最终批准时会合并已确认加班和有效申请，重叠时段只算一次。仅按打卡时请填 0。"
                          extra="0 = 不限制">
                          <InputNumber min={0} max={10000} step={30} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="max_minutes_per_week" label="每周加班上限(分)" tooltip="启用计时且须审批的规则按周一到周日检查。提交和最终批准时会核对上限。仅按打卡时请填 0。"
                          extra="0 = 不限">
                          <InputNumber min={0} max={10000} step={30} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item name="show_month_accumulate" label="申请单显示当月累计" valuePropName="checked">
                          <Switch />
                        </Form.Item>
                      </Col>
                    </Row>
                  </>
                ),
              },
              {
                key: 'rest', label: '休息扣除',
                children: (
                  <>
                    <Row gutter={12}>
                      <Col span={8}>
                        <Form.Item name="rest_deduct_mode" label="扣除方式" extra="用于重算请选择不扣除。班次内的休息仍按所选计时方式处理。">
                          <Select options={Object.entries(REST_DEDUCT).map(([value, label]) => ({ value, label }))} />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name="rest_when" label="何时扣除">
                          <Select options={[
                            { value: 'on_submit', label: '申请时自动扣除' },
                            { value: 'on_calc', label: '系统计算有效时长时扣除' },
                          ]} />
                        </Form.Item>
                      </Col>
                    </Row>
                    {restDeductMode === 'direct' && (
                      <>
                        <Row gutter={12}>
                          <Col span={10}>
                            <Form.Item name="rest_deduct_scope" label="扣除设置">
                              <Select options={Object.entries(REST_SCOPE).map(([value, label]) => ({ value, label }))} />
                            </Form.Item>
                          </Col>
                        </Row>
                        {restScope === 'fixed_segment' && (
                          <Form.Item label="固定休息时段" extra="例如12:00至13:00；只扣除与加班重合的时间。保存此项不代表已用于计算，请查看本页功能说明。">
                            <Form.List name="rest_fixed_segments">
                              {(fields, { add, remove }) => <Space direction="vertical">
                                {fields.map(field => <Space key={field.key} align="baseline">
                                  <Form.Item name={[field.name, 0]} rules={[{ required: true, message: '请选择休息开始时间' }]}><Input type="time" aria-label="休息开始时间" /></Form.Item>
                                  <span>至</span>
                                  <Form.Item name={[field.name, 1]} rules={[{ required: true, message: '请选择休息结束时间' }]}><Input type="time" aria-label="休息结束时间" /></Form.Item>
                                  <Button onClick={() => remove(field.name)}>移除时段</Button>
                                </Space>)}
                                <Button onClick={() => add(['12:00', '13:00'])}>添加休息时段</Button>
                              </Space>}
                            </Form.List>
                          </Form.Item>
                        )}
                        {restScope === 'fixed_amount' && (
                          <Row gutter={12}>
                            <Col span={7}>
                              <Form.Item name="rest_reduce_full_minutes" label="每次满(分钟)"
                                extra="如 240 = 满4小时">
                                <InputNumber min={0} max={1440} style={{ width: '100%' }} />
                              </Form.Item>
                            </Col>
                            <Col span={7}>
                              <Form.Item name="rest_reduce_deduct_minutes" label="扣除(分钟)"
                                extra="须 ≤ 满足值；文档例：满3扣0.5/满4扣1/满6扣1.5/满8扣2">
                                <InputNumber min={0} max={1440} style={{ width: '100%' }} />
                              </Form.Item>
                            </Col>
                            <Col span={10}>
                              <Text type="secondary" style={{ fontSize: 12 }}>
                                例：加班 5 小时，按「满4扣1」规则扣除 1 小时。
                              </Text>
                            </Col>
                          </Row>
                        )}
                      </>
                    )}
                  </>
                ),
              },
            ]}
          />
          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </AttendanceWriteModal>
    </div>
  )
}
