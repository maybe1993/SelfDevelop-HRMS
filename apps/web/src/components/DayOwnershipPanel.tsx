import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceConfirm, useAttendanceAccess } from './AttendanceAccess'
import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Form, Input, Select, Space, Table, Tag } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'
import { ErrorState } from './States'

type Scene = { key: string; name: string; methods: string[]; detail: string; consumer_supported: boolean; supported_methods: string[] }
type Snapshot = { name: string; scenario: string; method: string; scope_type: string; scope_values: number[]; timezone: string; claim_mode: string; day_type_basis: string; round_basis: string; period_basis: string; conflict_action: string; boundary_time: string }
type Version = { id: number; plan_id: number; version: number; snapshot: Snapshot; effective_from: string; effective_to: string; digest: string; state: string; event_id: number; consumer_supported: boolean; replacement_from?: string | null }
type Option = { id: number; name: string }
const base = '/v1/attendance/settings/day-policies'
const names: Record<string, string> = { start_day: '开始日', end_day: '结束日', natural_split: '按自然日拆分', schedule_day: '排班日', natural_day: '自然日', natural_month: '自然月', fixed_cutoff: '固定日切时间', provided_work_date: '导入时明确的考勤归属日', by_schedule: '按排班匹配（待接入）', nearest_shift: '就近班次', nearest_workday_shift: '就近工作日班次', workday_first: '优先工作日班次', actual_year_split: '按实际日期分年扣额度', application_year: '申请所在年度', attendance_period: '考勤周期', attribution_day: '工时归属日', approved_at: '批准生效日', updated_at: '资料更新日', application_start: '申请开始日', per_day: '按归属日合并后取整', per_sheet: '逐单取整（待接入）', per_period: '按周期汇总（待接入）', company: '明确的公司默认', employee: '指定人员', position: '指定职位', department: '直属部门' }
const label = (v: string) => names[v] ?? v
export function DayOwnershipPanel({ employees, positions, departments }: { employees: Option[]; positions: Option[]; departments: Option[] }) {
  const [scenes, setScenes] = useState<Scene[]>([])
  const [rows, setRows] = useState<Version[]>([])
  const [canManage, setCanManage] = useState(false)
  const [canPublish, setCanPublish] = useState(false)
  const [previewForm] = Form.useForm()
  const [previewResult, setPreviewResult] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()
  const sceneKey = Form.useWatch('scenario', form) as string | undefined
  const scope = Form.useWatch('scope_type', form) as string | undefined
  const [planId, setPlanId] = useState<number | undefined>()
  const { message } = App.useApp()
  const modal = useAttendanceConfirm()
  const access = useAttendanceAccess()
  const load = async () => {
    try {
      const info = await api.get<{ scenes: Scene[]; can_manage: boolean; can_publish: boolean }>(`${base}/catalog`)
      setScenes(info.scenes); setCanManage(info.can_manage && access.can('companyWrite')); setCanPublish(info.can_publish && access.can('companyCalculate'))
      setRows(info.can_manage && access.can('companyWrite') ? await api.get<Version[]>(base) : []); setError(null)
    } catch (e) { setError(e) }
  }
  useEffect(() => { if (access.can('catalog')) void load() }, [])
  const edit = (row?: Version) => {
    setPlanId(row?.plan_id); form.resetFields()
    form.setFieldsValue(row ? { ...row.snapshot, effective_from: row.effective_from, effective_to: row.effective_to } : { name: '', scenario: 'overtime_approval', method: 'start_day', scope_type: 'employee', scope_values: [], effective_from: dayjs().format('YYYY-MM-DD'), effective_to: dayjs().endOf('year').format('YYYY-MM-DD'), timezone: 'Asia/Shanghai', claim_mode: 'provided_work_date', day_type_basis: 'attribution_day', round_basis: 'per_day', period_basis: 'attribution_day', conflict_action: 'block', boundary_time: '00:00' })
    setOpen(true)
  }
  const save = async () => {
    try {
      const v = await form.validateFields(); setSaving(true)
      await api.post(base, { ...v, plan_id: planId ?? null, scope_values: v.scope_type === 'company' ? [] : v.scope_values })
      message.success('新版本已保存，尚未用于计算'); setOpen(false); await load()
    } catch (e) { if (e instanceof Error) message.error(e.message) }
    finally { setSaving(false) }
  }
  const change = (r: Version) => {
    const kind = r.state === 'enabled' ? 'stopped' : 'enabled'
    const approval = ['leave_quota', 'makeup', 'outing', 'business_trip'].includes(r.snapshot.scenario)
    const effects: Record<string, string> = {
      overtime_approval: '开始日审批加班须与另行启用的加班重合时段规则一致。',
      leave_attendance: '已批准请假与班次净工作时间重合的部分记在排班日。须有前后相邻有效排班，重叠请假只计一次，假期额度按额度规则另算。',
      leave_quota: '按请假开始日期匹配整单方案，按请假工时实际发生的年度扣额度。待审批申请会复核预占时的版本，已入账额度保留原生效记录。',
      makeup: '按目标排班日期匹配，批准时复核实际打卡时间、缺卡情况和补卡规则。补入打卡后须重算考勤。',
      schedule: '按排班日期核对，须有前后相邻有效排班。',
      punch: '须有前后相邻有效排班。打卡方案另查跨日卡片冲突，原始卡保留。',
    }
    const effect = effects[r.snapshot.scenario]
    modal.confirm({ title: kind === 'enabled' ? (approval ? '启用此归属方案？' : '将此归属方案用于主动重算？') : '暂停此归属版本？', content: `${r.snapshot.name}，版本${r.version}，${r.effective_from}至${r.effective_to}，${scopeLabel(r.snapshot)}。${effect}新版本从明确开始日接替旧版，旧版不自动复活；暂停后不回落低优先级。${approval ? '' : '旧结果需主动重算，工资不自动改写。'}`, okText: kind === 'enabled' ? (approval ? '确认启用' : '确认用于重算') : '确认暂停', cancelText: '返回', onOk: async () => {
      try { await api.post(`${base}/${r.id}/${kind}`, { expected_digest: r.digest, expected_event_id: r.event_id }); await load() }
      catch (e) { message.error(e instanceof Error ? e.message : '状态未保存，请核对'); throw e }
    } }, 'companyCalculate')
  }
  const preview = async () => { setPreviewResult(null); try { const v = await previewForm.validateFields(); const r = await api.post<{ selected: Version | null; reason: string }>(`${base}/preview`, v); setPreviewResult(r.selected ? `${r.selected.snapshot.name}，版本${r.selected.version}；${r.selected.state === 'stopped' ? '已暂停，不回落' : '已匹配'}。${r.reason}` : r.reason) } catch (e) { message.error(e instanceof Error ? e.message : '核对失败') } }
  const scopeLabel = (s: Snapshot) => s.scope_type === 'company' ? label('company') : `${label(s.scope_type)}：${s.scope_values.map(id => (s.scope_type === 'position' ? positions : s.scope_type === 'department' ? departments : employees).find(p => p.id === id)?.name ?? '范围资料待核对').join('、')}`
  const scene = scenes.find(s => s.key === sceneKey)
  const people = scope === 'position' ? positions : scope === 'department' ? departments : employees
  if (!access.can('catalog')) return null
  return <>
    <Alert type="info" showIcon message="按场景分别配置跨天归属" description="工时所属日、工作日或节假日类型、请假额度年度、统计周期与工资结转不是同一件事。这里统一管理方案；尚未接入的场景只保存方案，不能启用，也不会覆盖旧入口当前的计算规则。外出、出差归属启用后，仍须另行保存并启用对应计时方案，归属本身不计时或重算。" />
    <Table style={{ marginTop: 12 }} rowKey="key" size="small" pagination={false} dataSource={scenes} columns={[
      { title: '场景', dataIndex: 'name' }, { title: '需分别核对的内容', dataIndex: 'detail' }, { title: '当前能力', render: (_, r) => <Tag color={r.consumer_supported ? 'blue' : 'default'}>{r.consumer_supported ? (r.key === 'leave_quota' ? '可启用实际年度分账' : '已支持的方式可用于核对重算') : '仅保存方案，未接入计算'}</Tag> },
    ]} />
    <Card title="多方案与版本" style={{ marginTop: 16 }} extra={<Space><Button onClick={() => void load()}>刷新方案</Button>{canManage && <AttendanceWriteButton operation="companyWrite" onClick={() => edit()}>新增归属方案</AttendanceWriteButton>}</Space>}>
      <Alert type="info" message="人员优先于职位，职位优先于直属部门，再到明确的公司默认。同级冲突暂停，空范围不代表全公司。范围依据当前档案，尚未还原历史任职。版本只追加，不覆盖已用记录。" />
      {error ? <ErrorState error={error} onRetry={() => void load()} /> : !canManage ? <p>方案管理需要全公司考勤管理范围；此处仅展示通用说明。</p> : <Table rowKey="id" size="small" style={{ marginTop: 12 }} dataSource={rows} pagination={{ pageSize: 10 }} columns={[
        { title: '方案', render: (_, r) => `${r.snapshot.name}，版本${r.version}` }, { title: '场景', render: (_, r) => scenes.find(s => s.key === r.snapshot.scenario)?.name }, { title: '归属方式', render: (_, r) => label(r.snapshot.method) }, { title: '范围', render: (_, r) => scopeLabel(r.snapshot) }, { title: '日期', render: (_, r) => `${r.effective_from}至${r.effective_to}` },
        { title: '状态', render: (_, r) => r.replacement_from ? `自${r.replacement_from}被新版接替，原日期之前仍按旧版核对` : r.state === 'enabled' ? (r.snapshot.scenario === 'leave_quota' ? '已启用，按申请开始日期匹配' : r.snapshot.scenario === 'makeup' ? '已启用，按目标排班日期匹配' : '已确认用于重算，仍需匹配业务规则') : r.state === 'stopped' ? '已暂停，不自动回落' : '仅保存，未用于计算' },
        { title: '操作', render: (_, r) => <Space wrap><AttendanceWriteButton operation="companyWrite" onClick={() => edit(r)}>复制为新版本</AttendanceWriteButton><AttendanceWriteButton operation="companyCalculate" disabled={!r.consumer_supported || !canPublish || !!r.replacement_from} onClick={() => change(r)}>{r.state === 'enabled' ? '暂停版本' : ['leave_quota', 'makeup', 'outing', 'business_trip'].includes(r.snapshot.scenario) ? '启用方案' : '用于重算'}</AttendanceWriteButton></Space> },
      ]} />}
      {canManage && <Form form={previewForm} layout="inline" initialValues={{ work_date: dayjs().format('YYYY-MM-DD'), scenario: 'overtime_approval' }}>
        <Form.Item name="employee_id" label="核对员工" rules={[{ required: true }]}><Select aria-label="核对员工" style={{ width: 180 }} options={employees.map(p => ({ value: p.id, label: p.name }))} /></Form.Item>
        <Form.Item name="work_date" label="核对日期" rules={[{ required: true }]}><Input style={{ width: 130 }} /></Form.Item>
        <Form.Item name="scenario" label="核对场景"><Select style={{ width: 160 }} options={scenes.map(s => ({ value: s.key, label: s.name }))} /></Form.Item>
        <AttendanceWriteButton operation="companyWrite" onClick={() => void preview()}>核对选用方案</AttendanceWriteButton>
      </Form>}
      {previewResult && <Alert style={{ marginTop: 12 }} message={previewResult} type="info" />}
    </Card>
    <AttendanceWriteModal operation="companyWrite" title={planId ? '保存同一方案的新版本' : '新增跨天归属方案'} open={open} onCancel={() => setOpen(false)} onOk={() => void save()} confirmLoading={saving} okText="保存新版本" cancelText="返回" width={760}>
      <Form form={form} layout="vertical" onValuesChange={(v: Partial<Snapshot>) => { if (v.scenario) form.setFieldsValue({ method: scenes.find(s => s.key === v.scenario)?.methods[0] }); if (v.scope_type) form.setFieldsValue({ scope_values: [] }) }}>
        <Form.Item name="name" label="方案名称" rules={[{ required: true }]}><Input maxLength={64} /></Form.Item>
        <Form.Item name="scenario" label="业务场景" rules={[{ required: true }]}><Select disabled={!!planId} options={scenes.map(s => ({ value: s.key, label: s.name }))} /></Form.Item>
        <Form.Item name="method" label="归属方式" rules={[{ required: true }]}><Select options={scene?.methods.map(m => ({ value: m, label: label(m) + (scene.supported_methods.includes(m) ? '' : '（仅方案，未接入）') }))} /></Form.Item>
        <Form.Item name="scope_type" label="适用范围" rules={[{ required: true }]}><Select options={['employee', 'position', 'department', 'company'].map(v => ({ value: v, label: label(v) }))} /></Form.Item>
        {scope === 'company' ? <Alert type="warning" message="已选择公司默认；不是把空人员名单当成全公司。更高优先级方案优先，同级冲突仍拒绝。" /> : <Form.Item name="scope_values" label="范围名单" rules={[{ required: true, message: '请选择范围' }]}><Select mode="multiple" showSearch optionFilterProp="label" options={people.map(p => ({ value: p.id, label: p.name }))} /></Form.Item>}
        <Space align="start"><Form.Item name="effective_from" label="开始日期" rules={[{ required: true }, { pattern: /^\d{4}-\d{2}-\d{2}$/, message: '请按年-月-日填写' }]}><Input /></Form.Item><Form.Item name="effective_to" label="结束日期" rules={[{ required: true }, { pattern: /^\d{4}-\d{2}-\d{2}$/, message: '请按年-月-日填写' }]}><Input /></Form.Item></Space>
        <Form.Item name="timezone" label="时区（首批仅上海时区可用于计算）"><Input /></Form.Item>
        {['punch', 'makeup', 'overtime_approval', 'overtime_fixed'].includes(sceneKey ?? '') && <Form.Item name="claim_mode" label="打卡归属依据"><Select options={['provided_work_date', 'by_schedule'].map(v => ({ value: v, label: label(v) }))} /></Form.Item>}
        {['overtime_approval', 'overtime_fixed', 'comprehensive_hours'].includes(sceneKey ?? '') && <Form.Item name="day_type_basis" label="工作日、休息日、节假日的判断依据"><Select options={['attribution_day', 'natural_day', 'schedule_day'].map(v => ({ value: v, label: label(v) }))} /></Form.Item>}
        {['overtime_approval', 'overtime_fixed', 'leave_attendance', 'comprehensive_hours'].includes(sceneKey ?? '') && <Form.Item name="round_basis" label="取整汇总方式"><Select options={['per_day', 'per_sheet', 'per_period'].map(v => ({ value: v, label: label(v) }))} /></Form.Item>}
        {['monthly_report', 'settlement'].includes(sceneKey ?? '') && <Form.Item name="period_basis" label="统计或结转期间依据"><Select options={['attribution_day', 'natural_month', 'attendance_period', 'approved_at', 'updated_at', 'application_start'].map(v => ({ value: v, label: label(v) }))} /></Form.Item>}
        {sceneKey === 'business_day' && <Form.Item name="boundary_time" label="业务日切时间（其他场景首批保持00:00）"><Input /></Form.Item>}
        <Form.Item name="conflict_action" label="归属不明或相邻班次冲突时"><Select options={[{ value: 'block', label: '暂停处理，保留旧结果' }]} /></Form.Item>
      </Form>
      <Alert type="warning" message={sceneKey === 'leave_quota' ? '保存后先核对方案内容，再决定是否启用。审批时会核对申请预留额度时采用的方案。' : '保存后先核对方案，再决定是否用于考勤重算。可用方式见各场景说明。重算前请补齐前后相邻日期的排班，跨天打卡须明确实际日期和所属排班日期。'} />
    </AttendanceWriteModal>
  </>
}
