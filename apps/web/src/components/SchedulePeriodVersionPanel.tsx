import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type Row = {
  period_name?: string
  limit_action?: 'warn' | 'block'
  data_issue?: string | null
  period_warn_hours: string | null
  id: number; name: string; version: number; employee_ids: number[]; start_date: string; end_date: string
  state: string; event_id: number; history: { action: string; at: string; actor_id: number; reason: string }[]
}
const base = '/v1/attendance/settings/period-warning-versions'
function SchedulePeriodVersionPanelContent({ employees, sources, periods }: {
  periods: { id: number; name: string; status: string }[]
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; period_warn_hours: number | null }[]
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
      const period = await api.get<{ digest: string }>(`${base}/periods/${values.period_id}`)
      await api.post(base, { ...values, expected_digest: source.digest, expected_period_digest: period.digest })
      setOpen(false); form.resetFields(); await load(); message.success('已保存周期预警版本，尚未启用')
    } catch (e) { message.error(e instanceof Error ? e.message : '保存失败，请刷新后核对') }
    finally { setBusy(false) }
  }
  const act = async () => {
    if (!target || !reason.trim()) { message.error('请填写操作原因'); return }
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, { expected_event_id: target.row.event_id, action: target.action, reason })
      setTarget(null); await load(); message.success('周期预警版本状态已更新，记录已保留')
    } catch (e) { message.error(e instanceof Error ? e.message : '操作失败，请核对') }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="周期排班工时预警"
      description="按一个完整考勤周期核对排班净工时，扣休息、休息班计0。超过上限时按方案提醒或禁止保存。已有排班超限时，可分次减少能核对的工时。等于上限可以保存。调班提交和最终批准时都会核对。资料不齐或跨夜归属无法核对时显示暂不能确认。版本须选择完整考勤周期、选择员工并另行启用，跨月也读取整个周期；周期或适用范围变化后提示待核对，须另存版本。旧设置不自动启用。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton onClick={() => setOpen(true)}>保存周期预警版本</AttendanceWriteButton>
    <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '规则与版本', render: (_, r) => `${r.name} · 第${r.version}版` },
      { title: '考勤周期', dataIndex: 'period_name' },
      { title: '周期预警值', render: (_, r) => r.period_warn_hours != null ? `${r.period_warn_hours} 小时` : '待核对' },
      { title: '超过上限时', render: (_, r) => r.limit_action === 'block' ? '禁止保存' : '只提醒' },
      { title: '排班日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Space direction="vertical"><Tag>{r.data_issue ? '资料待核对' : r.state === 'enabled' ? '已启用' : r.state === 'stopped' ? '已停止' : '尚未启用'}</Tag>{r.data_issue && <span>{r.data_issue}</span>}</Space> },
      { title: '操作', render: (_, r) => <AttendanceWriteButton disabled={!!r.data_issue} onClick={() => { setReason(''); setTarget({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '停止预警' : '启用预警'}</AttendanceWriteButton> },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map((e, i) => <span key={i}>{e.action === 'enabled' ? '启用' : '停止'} · {e.at} · 操作账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal title="保存周期排班工时预警版本" open={open} onCancel={() => setOpen(false)} onOk={() => void save()} confirmLoading={busy} okText="保存版本" cancelText="返回">
      <Form form={form} layout="vertical" initialValues={{ limit_action: 'warn' }}>
        <Form.Item name="limit_action" label="超过上限时" rules={[{ required: true }]}>
          <Select options={[{ value: 'warn', label: '只提醒，允许保存' }, { value: 'block', label: '禁止保存' }]} />
        </Form.Item>
        <Form.Item name="source_id" label="合规规则" rules={[{ required: true }]}><Select options={sources.filter(s => s.period_warn_hours != null && s.period_warn_hours > 0).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="period_id" label="考勤周期" rules={[{ required: true }]}><Select options={periods.filter(p => p.status === 'active').map(p => ({ value: p.id, label: p.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal title={target?.action === 'enabled' ? '启用周期排班工时预警' : '停止周期排班工时预警'} open={!!target} onCancel={() => setTarget(null)} onOk={() => void act()} confirmLoading={busy} okText="确认操作" cancelText="返回">
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="操作原因" placeholder="请填写操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export const SchedulePeriodVersionPanel = withCompanyAttendanceScope(SchedulePeriodVersionPanelContent)
