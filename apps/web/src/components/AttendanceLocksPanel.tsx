import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type LockRow = {
  id: number; name: string; start_date: string; end_date: string; employee_ids: number[]
  state: string; event_id: number; reason: string
  history: { id: number; action: string; actor_id: number; reason: string; at: string }[]
}
const base = '/v1/attendance/settings/period-locks'

export function AttendanceLocksPanel({ employees }: { employees: { id: number; name: string }[] }) {
  const [rows, setRows] = useState<LockRow[]>([])
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [unlocking, setUnlocking] = useState<LockRow | null>(null)
  const [reason, setReason] = useState('')
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const load = async () => {
    try { setRows(await api.get<LockRow[]>(base)); setError(null) }
    catch (e) { setError(e) }
  }
  useEffect(() => { void load() }, [])
  const save = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      await api.post(base, values)
      setOpen(false); form.resetFields(); await load()
      message.success('已锁定选定员工和日期')
    } catch (e) { message.error(e instanceof Error ? e.message : '锁定失败，请核对') }
    finally { setSaving(false) }
  }
  const unlock = async () => {
    if (!unlocking || !reason.trim()) { message.error('请填写解锁原因'); return }
    setSaving(true)
    try {
      await api.post(`${base}/${unlocking.id}/unlock`, { expected_event_id: unlocking.event_id, reason })
      setUnlocking(null); await load(); message.success('已解锁，操作记录已保留')
    } catch (e) { message.error(e instanceof Error ? e.message : '解锁失败，请核对') }
    finally { setSaving(false) }
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Alert type="info" showIcon message="锁定具体考勤期间"
      description="可选择一位或多位员工及日期。批量重算时，所选期间内有锁定记录的员工会整人跳过，保留全部原考勤结果，其他员工照常计算。锁定期间仍禁止排班、打卡导入、请假加班补卡的生效或撤销及月报刷新。跨夜按已启用归属方案核对。解锁须填写原因；员工名单按锁定时保存。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton operation="companyWrite" type="primary" onClick={() => setOpen(true)}>锁定具体期间</AttendanceWriteButton>
    <Table<LockRow> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '名称', dataIndex: 'name' },
      { title: '日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Tag color={r.state === 'locked' ? 'red' : 'green'}>{r.state === 'locked' ? '已锁定' : '已解锁'}</Tag> },
      { title: '操作', render: (_, r) => r.state === 'locked' ? <AttendanceWriteButton operation="companyWrite" onClick={() => { setReason(''); setUnlocking(r) }}>解锁</AttendanceWriteButton> : null },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map(e =>
      <span key={e.id}>{e.action === 'locked' ? '锁定' : '解锁'} · {e.at} · 经办账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal operation="companyWrite" title="锁定具体考勤期间" open={open} onCancel={() => setOpen(false)} onOk={() => void save()}
      confirmLoading={saving} okText="确认锁定" cancelText="返回">
      <Form form={form} layout="vertical">
        <Form.Item name="name" label="名称" rules={[{ required: true, whitespace: true }]}><Input maxLength={64} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}>
          <Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} />
        </Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="reason" label="锁定原因" rules={[{ required: true, whitespace: true }]}><Input.TextArea maxLength={300} /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="companyWrite" title="解锁考勤期间" open={!!unlocking} onCancel={() => setUnlocking(null)}
      onOk={() => void unlock()} confirmLoading={saving} okText="确认解锁" cancelText="返回">
      <p>{unlocking?.name} · {unlocking?.start_date} 至 {unlocking?.end_date}</p>
      <Input.TextArea aria-label="解锁原因" placeholder="请填写解锁原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}
