import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from './AttendanceAccess'
import { ErrorState } from './States'

const base = '/v1/attendance/public-attendance'
const notice = '公出计入出勤需另存并启用方案，再正常重算。按排班内实际有效分钟计算，与打卡和已启用豁免合并，重复时间只计一次；需打卡的公出只认批准与有效打卡重合的时间。其他缺卡仍须补卡，结账前不直接记旷工。旧单列统计、请假额度和原卡保留，不增加加班，已锁定工资不改。'
type Kind = 'outing' | 'trip'
type Event = { id: number; action: string; reason: string; created_at: string }
type Row = { id: number; name: string; replaces_id: number | null; outing_rule_id: number | null; outing_day_id: number | null; trip_rule_id: number | null; trip_day_id: number | null; employee_ids: number[]; start_date: string; end_date: string; digest: string; state: string; message: string; last_event_id: number; events: Event[] }
type Review = { id: number; version: number; digest: string; state: string; snapshot: { name: string; kind: Kind; punch_required: boolean } }
type Plan = { id: number; version: number; digest: string; event_id: number; state: string; snapshot: { name: string; scenario: string; method: string } }
const labels: Record<Kind, string> = { outing: '外出', trip: '出差' }
const states: Record<string, string> = { draft: '仅保存', enabled: '已用于公出出勤', stopped: '已暂停', replaced: '已接替', needs_review: '待核对' }

function PublicAttendancePanelContent({ employees, candidatesReady }: { employees: { id: number; name: string }[]; candidatesReady: boolean }) {
  const access = useAttendanceAccess()
  const [rows, setRows] = useState<Row[]>([])
  const [reviews, setReviews] = useState<Review[]>([])
  const [plans, setPlans] = useState<Plan[]>([])
  const [error, setError] = useState<unknown>(null)
  const [ready, setReady] = useState(false)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [operation, setOperation] = useState<{ row: Row; action: 'enabled' | 'stopped' } | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [view, setView] = useState<Row | null>(null)
  const [form] = Form.useForm()
  const [actionForm] = Form.useForm()
  const generation = useRef(0)
  const alive = useRef(true)
  const { message } = App.useApp()
  const kinds: Kind[] = Form.useWatch('kinds', form) ?? []
  const load = async () => {
    const seq = ++generation.current
    setReady(false); setRows([]); setReviews([]); setPlans([]); setView(null); setError(null)
    if (!access.can('write')) return
    try {
      const [r, v, p] = await Promise.all([api.get<Row[]>(base), api.get<Review[]>('/v1/attendance/public-outing-rule-versions'), api.get<Plan[]>('/v1/attendance/settings/day-policies')])
      if (alive.current && generation.current === seq) { setRows(r); setReviews(v); setPlans(p); setReady(true) }
    } catch (e) { if (alive.current && generation.current === seq) setError(e) }
  }
  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; generation.current += 1 } }, [])
  useEffect(() => { if (!candidatesReady) { setOpen(false); form.resetFields() } }, [candidatesReady, form])
  const save = async () => {
    const v = await form.validateFields().catch(() => null)
    if (!v || !ready || !candidatesReady || busy || !access.can('write')) return
    const selected: Kind[] = v.kinds
    const body: Record<string, unknown> = { name: v.name, employee_ids: v.employee_ids, start_date: v.start_date, end_date: v.end_date, replaces_id: v.replaces_id ?? null, outing: null, trip: null }
    for (const kind of selected) {
      const rule = reviews.find(r => r.id === v[kind + '_rule_id'] && r.state === 'review_only' && r.snapshot.kind === kind)
      const plan = plans.find(p => p.id === v[kind + '_day_id'] && p.state === 'enabled' && p.snapshot.scenario === (kind === 'trip' ? 'business_trip' : 'outing') && p.snapshot.method === 'schedule_day')
      if (!rule || !plan) { message.error('选用的公出规则或归属已变化，请重新加载后核对'); return }
      body[kind] = { rule_id: rule.id, expected_rule_digest: rule.digest, day_id: plan.id, expected_day_digest: plan.digest, event_id: plan.event_id }
    }
    setBusy(true); const seq = generation.current
    try {
      await api.post(base, body)
      if (!alive.current || generation.current !== seq) return
      setOpen(false); form.resetFields(); message.success('公出出勤方案已保存，尚未启用或重算'); await load()
    } catch (e) { if (alive.current && generation.current === seq) { message.error(e instanceof Error ? e.message : '保存失败，请刷新后核对'); setOpen(false); await load() } }
    finally { if (alive.current) setBusy(false) }
  }
  const act = async () => {
    const v = await actionForm.validateFields().catch(() => null)
    if (!v || typeof v.reason !== 'string' || !v.reason.trim()) { setActionError('请填写操作原因后再保存'); return }
    if (!operation || busy || !access.can('calculate')) return
    setBusy(true); setActionError(null); const seq = generation.current
    try {
      await api.post(`${base}/${operation.row.id}/actions`, { checksum: operation.row.digest, expected_event_id: operation.row.last_event_id, action: operation.action, reason: v.reason })
      if (!alive.current || generation.current !== seq) return
      setOperation(null); actionForm.resetFields(); message.success('启停记录已保存，请按需要重算考勤'); await load()
    } catch (e) { if (alive.current && generation.current === seq) setActionError(e instanceof Error ? e.message : '操作失败，请刷新后核对') }
    finally { if (alive.current) setBusy(false) }
  }
  const names = (ids: number[]) => ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、')
  if (!access.can('write')) return null
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="公出计入出勤" description={notice} />
    <Space>
      <AttendanceWriteButton disabled={!ready || !candidatesReady || busy} onClick={() => { form.resetFields(); setOpen(true) }}>保存公出出勤方案</AttendanceWriteButton>
      <Button disabled={busy} onClick={() => { setOpen(false); setOperation(null); void load() }}>重新加载公出出勤方案</Button>
    </Space>
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : <Table<Row> rowKey="id" size="small" dataSource={rows} columns={[
      { title: '方案', dataIndex: 'name' }, { title: '员工', render: (_, r) => names(r.employee_ids) },
      { title: '排班日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '状态', render: (_, r) => <Tag>{states[r.state] ?? '待核对'}</Tag> },
      { title: '操作', render: (_, r) => <Space>
        <Button type="link" onClick={() => setView(r)}>查看依据</Button>
        <AttendanceWriteButton operation="calculate" type="link" disabled={busy || r.state === 'replaced' || r.state === 'needs_review'} onClick={() => { actionForm.resetFields(); setActionError(null); setOperation({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '暂停' : '启用'}</AttendanceWriteButton>
      </Space> },
    ]} />}
    <AttendanceWriteModal title="保存公出出勤方案" open={open && ready && candidatesReady} onCancel={() => { if (!busy) setOpen(false) }} onOk={() => void save()} okText="仅保存方案" cancelText="返回" confirmLoading={busy}>
      <Alert type="info" message={notice} />
      <Form form={form} layout="vertical" name="public-attendance-create">
        <Form.Item name="name" label="方案名称" rules={[{ required: true, whitespace: true, message: '请输入方案名称' }]}><Input maxLength={100} /></Form.Item>
        <Form.Item name="kinds" label="计入出勤的公出类型" rules={[{ required: true, type: 'array', min: 1, message: '请至少选择外出或出差' }]}><Select mode="multiple" options={[{ value: 'outing', label: '外出' }, { value: 'trip', label: '出差' }]} /></Form.Item>
        {kinds.map(kind => <div key={kind}>
          <Form.Item name={kind + '_rule_id'} label={`${labels[kind]}核对版本`} rules={[{ required: true, message: '请选择核对版本' }]}><Select options={reviews.filter(r => r.state === 'review_only' && r.snapshot.kind === kind).map(r => ({ value: r.id, label: `${r.snapshot.name} · 核对第${r.version}版（${r.snapshot.punch_required ? '需要打卡' : '无需打卡'}）` }))} /></Form.Item>
          <Form.Item name={kind + '_day_id'} label={`${labels[kind]}已启用的排班日归属`} rules={[{ required: true, message: '请选择已启用归属' }]}><Select options={plans.filter(p => p.state === 'enabled' && p.snapshot.scenario === (kind === 'trip' ? 'business_trip' : 'outing') && p.snapshot.method === 'schedule_day').map(p => ({ value: p.id, label: `${p.snapshot.name} · 第${p.version}版` }))} /></Form.Item>
        </div>)}
        <Form.Item name="employee_ids" label="选择员工" rules={[{ required: true, message: '请选择员工，空名单不代表全公司' }]}><Select mode="multiple" maxCount={200} optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="排班开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="排班结束日期（最多31天）" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="replaces_id" label="明确接替旧方案（选填，员工和日期须完全相同）"><Select allowClear options={rows.filter(r => r.last_event_id && r.state !== 'replaced').map(r => ({ value: r.id, label: r.name }))} /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="calculate" title={operation?.action === 'stopped' ? '暂停公出出勤方案' : '启用公出出勤方案'} open={operation != null} onCancel={() => { if (!busy) setOperation(null) }} onOk={() => void act()} okText="确认保存启停记录" cancelText="返回" confirmLoading={busy}>
      <Alert type="warning" showIcon message={notice} description={operation ? `${operation.row.name}；员工：${names(operation.row.employee_ids)}；日期：${operation.row.start_date} 至 ${operation.row.end_date}。已锁定期间不能改变。` : ''} />
      {actionError && <Alert type="error" message={actionError} />}
      <Form form={actionForm} layout="vertical" name="public-attendance-action"><Form.Item name="reason" label="操作原因" rules={[{ required: true, whitespace: true, message: '请输入操作原因' }]}><Input.TextArea maxLength={500} /></Form.Item></Form>
    </AttendanceWriteModal>
    <Modal title="公出出勤方案与启停历史" open={view != null} onCancel={() => setView(null)} footer={<Button onClick={() => setView(null)}>关闭</Button>}>
      {view && <><Descriptions column={1} items={[
        { key: 'name', label: '方案', children: view.name }, { key: 'people', label: '员工', children: names(view.employee_ids) },
        { key: 'dates', label: '排班日期', children: `${view.start_date} 至 ${view.end_date}` },
        { key: 'outing', label: '外出采用版本', children: view.outing_rule_id ? `规则编号${view.outing_rule_id}；归属编号${view.outing_day_id}` : '未纳入' },
        { key: 'trip', label: '出差采用版本', children: view.trip_rule_id ? `规则编号${view.trip_rule_id}；归属编号${view.trip_day_id}` : '未纳入' },
        { key: 'status', label: '核对结果', children: view.message },
      ]} /><Table<Event> rowKey="id" size="small" dataSource={view.events} columns={[{ title: '操作', render: (_, r) => r.action === 'enabled' ? '启用' : '暂停' }, { title: '原因', dataIndex: 'reason' }, { title: '时间', dataIndex: 'created_at' }]} /></>}
    </Modal>
  </Space>
}

export const PublicAttendancePanel = withCompanyAttendanceScope(PublicAttendancePanelContent)
