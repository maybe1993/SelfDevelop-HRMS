import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'
const base = '/v1/attendance/trip-execution'
const notice = '仅普通工作日白班出差、不需打卡且不含休息日，申报可跨日期。保存草稿后，须另行启用并重新计算考勤，才会单列统计出差分钟。单列分钟未并入出勤、异常、工资或调休。' +
  '暂停时，系统不会自动恢复旧方案。同一员工同一天的外出与出差旧单列方案不能同时启用。即使其中一项已暂停，也不能启用另一项。' +
  '如需同时把外出和出差计入出勤，请使用下方的「公出计入出勤」，重叠时段只计算一次。'
type Event = { id: number; action: string; reason: string; actor_id: number; created_at: string }
type Row = { id: number; name: string; replaces_id: number | null; rule_version_id: number; day_version_id: number; day_event_id: number; employee_ids: number[]; start_date: string; end_date: string; digest: string; state: string; message: string; last_event_id: number; events: Event[] }
type Review = { id: number; version: number; state: string; digest: string; snapshot: { name: string; kind: string; punch_required: boolean; count_rest_days: boolean; min_minutes: number | null; step_minutes: number | null; max_minutes: number | null } }
type Plan = { id: number; version: number; digest: string; event_id: number; state: string; snapshot: { name: string; scenario: string; method: string } }
const states: Record<string, string> = { draft: '仅保存', enabled: '已用于单列分钟', stopped: '已暂停', replaced: '已接替', needs_review: '待核对' }
function TripExecutionPanelContent({ employees, candidatesReady }: { employees: { id: number; name: string }[]; candidatesReady: boolean }) {
  const [rows, setRows] = useState<Row[]>([]); const [reviews, setReviews] = useState<Review[]>([]); const [plans, setPlans] = useState<Plan[]>([])
  const [error, setError] = useState<unknown>(null); const [ready, setReady] = useState(false); const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false)
  const [operation, setOperation] = useState<{ row: Row; action: 'enabled' | 'stopped' } | null>(null); const [view, setView] = useState<Row | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [form] = Form.useForm(); const [actionForm] = Form.useForm(); const generation = useRef(0); const { message } = App.useApp()
  const load = async () => {
    const seq = ++generation.current; setReady(false); setRows([]); setReviews([]); setPlans([]); setView(null); setError(null)
    try {
      const [r, v, p] = await Promise.all([api.get<Row[]>(base), api.get<Review[]>('/v1/attendance/public-outing-rule-versions'), api.get<Plan[]>('/v1/attendance/settings/day-policies')])
      if (generation.current === seq) { setRows(r); setReviews(v); setPlans(p); setReady(true) }
    } catch (e) { if (generation.current === seq) setError(e) }
  }
  useEffect(() => { void load(); return () => { generation.current += 1 } }, [])
  const selectedReview = Form.useWatch('rule_version_id', form)
  const review = reviews.find(v => v.id === selectedReview)
  const save = async () => {
    const v = await form.validateFields().catch(() => null); if (!v) return; const rule = reviews.find(r => r.id === v.rule_version_id); const plan = plans.find(p => p.id === v.day_version_id)
    if (!ready || !candidatesReady || !rule || !plan || busy) return
    setBusy(true)
    try {
      await api.post(base, { ...v, replaces_id: v.replaces_id ?? null, expected_rule_digest: rule.digest, expected_day_digest: plan.digest, day_event_id: plan.event_id })
      setOpen(false); form.resetFields(); await load(); message.success('出差计时方案已保存，尚未启用或重算')
    } catch (e) { message.error(e instanceof Error ? e.message : '保存失败，请重新加载后核对'); setOpen(false); await load() }
    finally { setBusy(false) }
  }
  const act = async () => {
    setActionError(null)
    const value = await actionForm.validateFields().catch(() => null)
    if (!value || typeof value.reason !== 'string' || !value.reason.trim()) { setActionError('请填写操作原因后再保存'); return }
    if (!operation || busy) return
    setBusy(true)
    try {
      await api.post(`${base}/${operation.row.id}/actions`, { checksum: operation.row.digest, expected_event_id: operation.row.last_event_id, action: operation.action, reason: value.reason })
      setOperation(null); actionForm.resetFields(); await load(); message.success('启停记录已保存。请到「考勤工作台」选择相关月份，点击「重新计算」，再到「考勤日报」查看。')
    } catch (e) { message.error(e instanceof Error ? e.message : '操作失败，请重新加载后核对'); setOperation(null); await load() }
    finally { setBusy(false) }
  }
  const employeeNames = (ids: number[]) => Array.isArray(ids) ? ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') : '名单待核对'
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="出差计时方案与单列分钟" description={notice} />
    <Space><AttendanceWriteButton disabled={!ready || !candidatesReady || busy} onClick={() => { form.resetFields(); setOpen(true) }}>保存出差计时方案</AttendanceWriteButton><AttendanceWriteButton operation="calculate" disabled={busy} onClick={() => { setOpen(false); setOperation(null); void load() }}>刷新计时方案</AttendanceWriteButton></Space>
    {!candidatesReady && <Alert type="warning" message="员工名单尚未完整读取，请先重试员工名单。" />}
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : <Table<Row> rowKey="id" size="small" dataSource={rows} columns={[
      { title: '计时方案', dataIndex: 'name' }, { title: '员工', render: (_, r) => employeeNames(r.employee_ids) },
      { title: '排班日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '状态', render: (_, r) => <><Tag color={r.state === 'enabled' ? 'green' : 'orange'}>{states[r.state] ?? '待核对'}</Tag><div>{r.message}</div></> },
      { title: '操作', render: (_, r) => <Space wrap><Button onClick={() => setView(r)}>查看方案与历史</Button>{r.state !== 'replaced' && <>
        <AttendanceWriteButton operation="calculate" disabled={!ready || busy || r.state === 'needs_review'} onClick={() => { actionForm.resetFields(); setActionError(null); setOperation({ row: r, action: 'enabled' }) }}>{r.last_event_id ? '恢复启用' : '启用单列分钟'}</AttendanceWriteButton>
        <AttendanceWriteButton operation="calculate" disabled={!ready || busy || !r.last_event_id || r.state === 'stopped'} onClick={() => { actionForm.resetFields(); setActionError(null); setOperation({ row: r, action: 'stopped' }) }}>暂停方案</AttendanceWriteButton>
      </>}</Space> },
    ]} />}
    <AttendanceWriteModal title="保存出差计时方案（尚未启用）" open={open} onCancel={() => { if (!busy) setOpen(false) }} onOk={() => void save()} okText="保存未启用方案" cancelText="返回" confirmLoading={busy} okButtonProps={{ disabled: !ready || !candidatesReady }}>
      <Alert showIcon type="info" message={notice} />
      <Form layout="vertical" form={form} name="trip-execution-create">
        <Form.Item name="name" label="计时方案名称" rules={[{ required: true, whitespace: true }]}><Input maxLength={100} /></Form.Item>
        <Form.Item name="rule_version_id" label="明确出差规则存档" rules={[{ required: true }]}><Select options={reviews.filter(r => r.state === 'review_only' && r.snapshot.kind === 'trip' && !r.snapshot.punch_required && !r.snapshot.count_rest_days).map(r => ({ value: r.id, label: `${r.snapshot.name} · 核对第${r.version}版（编号${r.id}）` }))} /></Form.Item>
        {review && <Alert type="warning" message={`固定参数：最小${review.snapshot.min_minutes ?? '未填'}；计时单位${review.snapshot.step_minutes ?? '未填'}；最大${review.snapshot.max_minutes ?? '未填'}分钟。请先用“公出参数试算”核对。`} />}
        <Form.Item name="day_version_id" label="明确已启用的出差排班日归属" rules={[{ required: true }]}><Select options={plans.filter(p => p.state === 'enabled' && p.snapshot.scenario === 'business_trip' && p.snapshot.method === 'schedule_day').map(p => ({ value: p.id, label: `${p.snapshot.name} · 第${p.version}版（编号${p.id}）` }))} /></Form.Item>
        <Form.Item name="employee_ids" label="选择员工" rules={[{ required: true }]}><Select mode="multiple" maxCount={200} disabled={!candidatesReady} optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="排班开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="排班结束日期（最多31天）" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="replaces_id" label="明确接替旧计时方案（选填，员工与日期必须完全相同）"><Select allowClear options={rows.filter(r => r.last_event_id && r.state !== 'replaced').map(r => ({ value: r.id, label: `${r.name}（编号${r.id}）` }))} /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="calculate" title={operation?.action === 'stopped' ? '暂停出差计时方案' : '启用出差单列分钟'} open={operation != null} onCancel={() => { if (!busy) setOperation(null) }} onOk={() => void act()} okText="确认保存启停记录" cancelText="返回" confirmLoading={busy}>
      <Alert type="warning" showIcon message={notice} description={operation ? `${operation.row.name}；员工：${employeeNames(operation.row.employee_ids)}；日期：${operation.row.start_date} 至 ${operation.row.end_date}。已锁定期间不能改变。` : ''} />
      {actionError && <Alert type="error" showIcon message={actionError} />}
      <Form form={actionForm} layout="vertical" name="trip-execution-action"><Form.Item name="reason" label="操作原因" rules={[{ required: true, whitespace: true, message: '请输入操作原因' }]}><Input.TextArea maxLength={500} /></Form.Item></Form>
    </AttendanceWriteModal>
    <Modal title="出差计时方案与启停历史" open={view != null} onCancel={() => setView(null)} footer={<Button onClick={() => setView(null)}>关闭</Button>}>
      {view && <><Alert type="info" message={notice} /><Descriptions column={1} items={[
        { key: 'name', label: '方案', children: `${view.name}（编号${view.id}）` }, { key: 'people', label: '员工', children: employeeNames(view.employee_ids) },
        { key: 'dates', label: '排班日期', children: `${view.start_date} 至 ${view.end_date}` }, { key: 'versions', label: '采用的规则', children: `规则存档${view.rule_version_id}；归属版本${view.day_version_id}；归属启用记录${view.day_event_id}` },
        { key: 'status', label: '状态', children: view.message }, { key: 'replacement', label: '明确接替', children: view.replaces_id ? `计时方案${view.replaces_id}` : '无' },
      ]} /><Table<Event> rowKey="id" size="small" dataSource={view.events} columns={[{ title: '操作', render: (_, e) => e.action === 'enabled' ? '启用' : '暂停' }, { title: '原因', dataIndex: 'reason' }, { title: '时间', dataIndex: 'created_at' }]} /></>}
    </Modal>
  </Space>
}

export const TripExecutionPanel = withCompanyAttendanceScope(TripExecutionPanelContent)
