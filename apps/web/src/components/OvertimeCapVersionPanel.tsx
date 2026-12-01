import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'
type Item = { employee_id: number; employee_name: string; employee_no: string; status: string; known_minutes: number; total_minutes: number | null; threshold_minutes: number; issues: string[] }
type Review = { review_digest: string; items: Item[]; as_of: string }
type Row = { id: number; version: number; name: string; period_name: string; ot_block_hours: string; employee_ids: number[]; start_date: string; end_date: string; state: string; event_id: number; data_issue?: string; basis_issue?: string; history: { action: string; at: string; actor_id: number; reason: string }[] }
const base = '/v1/attendance/settings/overtime-cap-versions'
function Results({ value }: { value: Review }) {
  return <Space direction="vertical" style={{ width: '100%' }}><p>核对时间：{value.as_of}。等于上限允许；资料待核对时不能启用。当前已经超过的旧资料不会自动修改，启用后检查后续申请和最终批准。</p>
    <Table<Item> rowKey="employee_id" size="small" pagination={false} dataSource={value.items} columns={[
      { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` },
      { title: '合并去重分钟', render: (_, r) => r.total_minutes == null ? `至少 ${r.known_minutes}，待核对` : r.total_minutes },
      { title: '上限分钟', dataIndex: 'threshold_minutes' },
      { title: '本次结果', render: (_, r) => <Space direction="vertical"><Tag>{r.status === 'needs_review' ? '资料待核对' : r.status === 'exceeded' ? '已超过上限' : '当前已知未超过上限'}</Tag>{r.issues.map((s, i) => <span key={i}>{s}</span>)}</Space> },
    ]} />
  </Space>
}
function OvertimeCapVersionPanelContent({ employees, sources, periods }: {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; ot_block_hours: number | null }[]
  periods: { id: number; name: string; status: string }[]
}) {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [review, setReview] = useState<Review | null>(null)
  const [target, setTarget] = useState<{ row: Row; action: string } | null>(null)
  const [actionReview, setActionReview] = useState<Review | null>(null)
  const [reason, setReason] = useState('')
  const [form] = Form.useForm()
  const actionRevision = useRef(0)
  const revision = useRef(0)
  const { message } = App.useApp()
  const reset = () => { revision.current += 1; setReview(null); setError(null) }
  const load = async () => { try { setRows(await api.get<Row[]>(base)); setError(null) } catch (e) { setError(e) } }
  useEffect(() => { void load() }, [])
  const run = async () => {
    const values = await form.validateFields(); const current = revision.current
    setBusy(true); setReview(null); setError(null)
    try { const v = await api.post<Review>(`${base}/preview`, values); if (revision.current === current) setReview(v) }
    catch (e) { if (revision.current === current) setError(e) }
    finally { setBusy(false) }
  }
  const save = async () => {
    if (!review) return
    const values = await form.validateFields(); setBusy(true)
    try {
      await api.post(base, { ...values, expected_review_digest: review.review_digest })
      reset(); setOpen(false); await load(); message.success('上限版本已保存，尚未启用')
    } catch (e) { setReview(null); setError(e) }
    finally { setBusy(false) }
  }
  const recheck = async () => {
    if (!target) return
    const current = actionRevision.current
    setBusy(true); setActionReview(null); setError(null)
    try { const v = await api.post<Review>(`${base}/${target.row.id}/preview`, {}); if (current === actionRevision.current) setActionReview(v) }
    catch (e) { if (current === actionRevision.current) setError(e) }
    finally { setBusy(false) }
  }
  const act = async () => {
    if (!target || !reason.trim() || (target.action === 'enabled' && !actionReview)) return
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, { action: target.action, expected_event_id: target.row.event_id, expected_review_digest: actionReview?.review_digest, reason: reason.trim() })
      setTarget(null); setActionReview(null); await load(); message.success('加班上限状态已更新，记录已保留')
    } catch (e) { setActionReview(null); setError(e) }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert showIcon type="warning" message="周期加班申请上限（须另行启用）" description="HR选择员工和完整考勤周期，核对后保存版本，另填原因启用。启用后检查增加占用的申请提交、重提和最终批准；资料不明暂停新增。明确缩短原时段可重提，最终批准仍重新核对当前周期。撤回、驳回、取消保留原处理规则；普通排班不拦。旧设置不自动启用，来源修改或停用不改写已保存的上限，需单独停止版本。列表状态和保存时结果不代表当前已经核对，请重新核对后启用。" />
    {error && !open && !target ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton onClick={() => { reset(); form.resetFields(); setOpen(true) }}>核对并保存加班上限版本</AttendanceWriteButton>
    <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '规则与版本', render: (_, r) => `${r.name} · 第${r.version}版` }, { title: '考勤周期', dataIndex: 'period_name' },
      { title: '上限小时', dataIndex: 'ot_block_hours' }, { title: '日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Space direction="vertical"><Tag>{r.state === 'stopped' ? '已停止' : r.state === 'enabled' ? '已启用' : '尚未启用'}{(r.data_issue || r.basis_issue) ? '·资料待核对' : ''}</Tag>{r.data_issue || r.basis_issue}</Space> },
      { title: '操作', render: (_, r) => <AttendanceWriteButton disabled={r.state !== 'enabled' && !!(r.data_issue || r.basis_issue)} onClick={() => { actionRevision.current += 1; setError(null); setReason(''); setActionReview(null); setTarget({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '停止加班上限' : '启用加班上限'}</AttendanceWriteButton> },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map((e, i) => <span key={i}>{e.action === 'enabled' ? '启用' : '停止'} · {e.at} · 操作账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal title="核对并保存周期加班申请上限" width={1100} open={open} onCancel={() => { reset(); setOpen(false) }} footer={<Space><Button onClick={() => { reset(); setOpen(false) }}>返回</Button><Button loading={busy} onClick={() => void run()}>生成上限核对预览</Button><AttendanceWriteButton type="primary" disabled={!review || busy} onClick={() => void save()}>核对无误，保存上限版本</AttendanceWriteButton></Space>}>
      <Form name="overtime-cap-version" form={form} layout="vertical" onValuesChange={reset} disabled={busy}>
        <Form.Item name="source_id" label="上限规则来源" rules={[{ required: true }]}><Select options={sources.filter(s => s.ot_block_hours != null && s.ot_block_hours > 0).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="period_id" label="上限适用考勤周期" rules={[{ required: true }]}><Select options={periods.filter(p => p.status === 'active').map(p => ({ value: p.id, label: p.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="上限适用员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="上限周期开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="上限周期结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
      {error ? <ErrorState error={error} onRetry={() => void run()} /> : null}{review && <Results value={review} />}
    </AttendanceWriteModal>
    <AttendanceWriteModal title={target?.action === 'enabled' ? '核对并启用加班上限' : '停止周期加班上限'} width={1100} open={!!target} onCancel={() => { actionRevision.current += 1; setTarget(null); setActionReview(null); setError(null) }} footer={<Space><Button onClick={() => { actionRevision.current += 1; setTarget(null); setActionReview(null); setError(null) }}>返回</Button>{target?.action === 'enabled' && <Button loading={busy} onClick={() => void recheck()}>重新核对启用依据</Button>}<AttendanceWriteButton type="primary" loading={busy} disabled={!reason.trim() || (target?.action === 'enabled' && (!actionReview || actionReview.items.some(i => i.total_minutes == null)))} onClick={() => void act()}>确认上限操作</AttendanceWriteButton></Space>}>
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="加班上限操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} placeholder="请填写启用或停止的原因" disabled={busy} />
      {error ? <ErrorState error={error} onRetry={() => void recheck()} /> : null}{actionReview && <Results value={actionReview} />}
    </AttendanceWriteModal>
  </Space>
}

export const OvertimeCapVersionPanel = withCompanyAttendanceScope(OvertimeCapVersionPanelContent)
