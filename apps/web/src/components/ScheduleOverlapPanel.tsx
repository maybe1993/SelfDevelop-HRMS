import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

export const SCHEDULE_OVERLAP_HINT = '按班次整体起止时间检查，包含休息；任何重叠都拒绝，首尾相接允许。旧开关只保存设置，请在下方另行保存并启用检查版本。'

type Row = {
  data_issue?: string | null
  id: number; name: string; version: number; employee_ids: number[]; start_date: string; end_date: string
  state: string; event_id: number; history: { action: string; at: string; actor_id: number; reason: string }[]
}
const base = '/v1/attendance/settings/overlap-versions'
function ScheduleOverlapPanelContent({ employees, sources }: {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; no_overlap_consecutive_days: boolean }[]
}) {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [target, setTarget] = useState<{ row: Row; action: string } | null>(null)
  const [reason, setReason] = useState('')
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const load = async () => {
    try { setRows(await api.get<Row[]>(base)); setError(null) } catch (e) { setError(e) }
  }
  useEffect(() => { void load() }, [])
  const save = async () => {
    const values = await form.validateFields()
    setBusy(true)
    try {
      const source = await api.get<{ digest: string }>(`${base}/sources/${values.source_id}`)
      await api.post(base, { ...values, expected_digest: source.digest })
      setOpen(false); form.resetFields(); await load(); message.success('已保存检查版本，尚未启用')
    } catch (e) { message.error(e instanceof Error ? e.message : '保存失败，请刷新后核对') }
    finally { setBusy(false) }
  }
  const act = async () => {
    if (!target || !reason.trim()) { message.error('请填写操作原因'); return }
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, { expected_event_id: target.row.event_id, action: target.action, reason })
      setTarget(null); await load(); message.success('检查版本状态已更新，记录已保留')
    } catch (e) { message.error(e instanceof Error ? e.message : '操作失败，请核对') }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="相邻两天排班重叠检查"
      description="先在合规规则中勾选连续两天班次不可重叠，再保存指定员工和日期的检查版本，并明确启用。按班次整体起止核对，包含休息，首尾相接允许；同批冲突整笔不保存。启用前会检查现有排班，停止后不再拦截。旧设置不自动启用。修改期限请在下方单独保存并启用；工时上限、审批和通知仍未接入。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton onClick={() => setOpen(true)}>保存重叠检查版本</AttendanceWriteButton>
    <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '规则与版本', render: (_, r) => `${r.name} · 第${r.version}版` },
      { title: '日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Space direction="vertical"><Tag>{r.data_issue ? '资料待核对' : r.state === 'enabled' ? '已启用' : r.state === 'stopped' ? '已停止' : '尚未启用'}</Tag>{r.data_issue && <span>{r.data_issue}</span>}</Space> },
      { title: '操作', render: (_, r) => <AttendanceWriteButton disabled={!!r.data_issue} onClick={() => { setReason(''); setTarget({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '停止检查' : '启用检查'}</AttendanceWriteButton> },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map((e, i) => <span key={i}>{e.action === 'enabled' ? '启用' : '停止'} · {e.at} · 经办账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal title="保存相邻排班检查版本" open={open} onCancel={() => setOpen(false)} onOk={() => void save()} confirmLoading={busy} okText="保存版本" cancelText="返回">
      <Form form={form} layout="vertical">
        <Form.Item name="source_id" label="合规规则" rules={[{ required: true }]}><Select options={sources.filter(s => s.no_overlap_consecutive_days).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal title={target?.action === 'enabled' ? '启用相邻排班检查' : '停止相邻排班检查'} open={!!target} onCancel={() => setTarget(null)} onOk={() => void act()} confirmLoading={busy} okText="确认操作" cancelText="返回">
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="操作原因" placeholder="请填写操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export const ScheduleOverlapPanel = withCompanyAttendanceScope(ScheduleOverlapPanelContent)
