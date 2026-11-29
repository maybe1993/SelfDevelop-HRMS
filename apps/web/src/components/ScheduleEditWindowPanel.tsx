import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type Row = {
  data_issue?: string | null
  edit_window_days?: number | null
  edit_window: string
  id: number; name: string; version: number; employee_ids: number[]; start_date: string; end_date: string
  state: string; event_id: number; history: { action: string; at: string; actor_id: number; reason: string }[]
}
const base = '/v1/attendance/settings/edit-window-versions'
function ScheduleEditWindowPanelContent({ employees, sources }: {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; edit_window: string }[]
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
      setOpen(false); form.resetFields(); await load(); message.success('已保存期限版本，尚未启用')
    } catch (e) { message.error(e instanceof Error ? e.message : '保存失败，请刷新后核对') }
    finally { setBusy(false) }
  }
  const act = async () => {
    if (!target || !reason.trim()) { message.error('请填写操作原因'); return }
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, { expected_event_id: target.row.event_id, action: target.action, reason })
      setTarget(null); await load(); message.success('期限版本状态已更新，记录已保留')
    } catch (e) { message.error(e instanceof Error ? e.message : '操作失败，请核对') }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="排班修改期限"
      description="按每次保存校验时的上海日期，支持本月、上月及以后，也可设置提前N天（0至92，今天加N天起允许）或每月截止日（1至31，截止当天仍可改上月、次日起仅可改本月，短月取月末，更早月份不可改）。所选区间是受保护的排班日期，不是启用操作期限。过期日期不能新增、覆盖、循环或清空排班，也不能改动其引用班次的考勤参数；仅改名称允许，已锁期间仍按原保护核对。已有排班保留，旧设置不自动启用，工时上限、审批和通知等未接入。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton onClick={() => setOpen(true)}>保存修改期限版本</AttendanceWriteButton>
    <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '规则与版本', render: (_, r) => `${r.name} · 第${r.version}版` },
      { title: '期限', render: (_, r) => r.edit_window === 'this_month' ? '本月及以后' : r.edit_window === 'last_month' ? '上月及以后' : r.edit_window === 'next_n_days' && r.edit_window_days != null ? `今天＋${r.edit_window_days}天及以后` : r.edit_window === 'day_of_month' && r.edit_window_days != null ? `每月${r.edit_window_days}日截止（含当天，短月取月末）` : '待核对' },
      { title: '排班日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Space direction="vertical"><Tag>{r.data_issue ? '资料待核对' : r.state === 'enabled' ? '已启用' : r.state === 'stopped' ? '已停止' : '尚未启用'}</Tag>{r.data_issue && <span>{r.data_issue}</span>}</Space> },
      { title: '操作', render: (_, r) => <AttendanceWriteButton disabled={!!r.data_issue} onClick={() => { setReason(''); setTarget({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '停止期限' : '启用期限'}</AttendanceWriteButton> },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map((e, i) => <span key={i}>{e.action === 'enabled' ? '启用' : '停止'} · {e.at} · 经办账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal title="保存排班修改期限版本" open={open} onCancel={() => setOpen(false)} onOk={() => void save()} confirmLoading={busy} okText="保存版本" cancelText="返回">
      <Form form={form} layout="vertical">
        <Form.Item name="source_id" label="合规规则" rules={[{ required: true }]}><Select options={sources.filter(s => ['this_month', 'last_month', 'next_n_days', 'day_of_month'].includes(s.edit_window)).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal title={target?.action === 'enabled' ? '启用排班修改期限' : '停止排班修改期限'} open={!!target} onCancel={() => setTarget(null)} onOk={() => void act()} confirmLoading={busy} okText="确认操作" cancelText="返回">
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="操作原因" placeholder="请填写操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export const ScheduleEditWindowPanel = withCompanyAttendanceScope(ScheduleEditWindowPanelContent)
