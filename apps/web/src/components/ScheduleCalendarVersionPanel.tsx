import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type Day = { date: string; kind: string; source: string; restricted: boolean; overtime_rest_only?: boolean }
type Preview = { source_digest: string; basis_digest: string; days: Day[] }
type Row = {
  id: number; name: string; calendar_name: string; version: number; employee_ids: number[]
  start_date: string; end_date: string; state: string; event_id: number
  data_issue?: string | null; basis_issue?: string | null
  history: { action: string; at: string; actor_id: number; reason: string }[]
}
const base = '/v1/attendance/settings/calendar-restriction-versions'
const dayColumns = [
  { title: '日期', dataIndex: 'date' },
  { title: '日期安排', render: (_: unknown, d: Day) => ({ work: '工作日', rest: '休息日', holiday: '节假日' }[d.kind] ?? '待核对') },
  { title: '依据', render: (_: unknown, d: Day) => ({ maintained: '已维护节假日/调休', special: '日历特殊日期', weekly: '每周安排', monthly: '每月安排', none: '无固定休息' }[d.source] ?? '待核对') },
  { title: '本版本限制', render: (_: unknown, d: Day) => d.restricted ? '禁止排工作班；可排休息班' : d.overtime_rest_only ? '有已批准加班时只能排休息班' : '本项不限制' },
]
function ScheduleCalendarVersionPanelContent({ employees, sources, calendars }: {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; rest_day_no_rest_shift: boolean; holiday_no_rest_shift: boolean; ot_day_rest_only?: boolean }[]
  calendars: { id: number; name: string }[]
}) {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [saved, setSaved] = useState<Preview | null>(null)
  const [target, setTarget] = useState<{ row: Row; action: string } | null>(null)
  const [reason, setReason] = useState('')
  const revision = useRef(0)
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const load = async () => {
    try { setRows(await api.get<Row[]>(base)); setError(null) } catch (e) { setError(e) }
  }
  useEffect(() => { void load() }, [])
  const reset = () => { revision.current += 1; setPreview(null) }
  const generate = async () => {
    const values = await form.validateFields(); const current = revision.current
    setBusy(true); setPreview(null)
    try {
      const result = await api.post<Preview>(`${base}/preview`, values)
      if (revision.current === current) setPreview(result)
    } catch (e) { message.error(e instanceof Error ? e.message : '预览失败，请核对日期安排') }
    finally { setBusy(false) }
  }
  const save = async () => {
    if (!preview) return
    const values = await form.validateFields(); setBusy(true)
    try {
      await api.post(base, { ...values, expected_source_digest: preview.source_digest, expected_basis_digest: preview.basis_digest })
      setOpen(false); reset(); form.resetFields(); await load(); message.success('日历限制版本已保存，尚未启用')
    } catch (e) { reset(); message.error(e instanceof Error ? e.message : '保存失败，请重新预览核对') }
    finally { setBusy(false) }
  }
  const act = async () => {
    if (!target || !reason.trim()) { message.error('请填写操作原因'); return }
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, { expected_event_id: target.row.event_id, action: target.action, reason })
      setTarget(null); await load(); message.success('日历限制状态已更新，记录已保留')
    } catch (e) { await load(); message.error(e instanceof Error ? e.message : '操作失败，请核对') }
    finally { setBusy(false) }
  }
  const read = async (id: number) => {
    try { setSaved(await api.get<Preview>(`${base}/${id}/preview`)) }
    catch (e) { message.error(e instanceof Error ? e.message : '读取逐日依据失败') }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="日历休息日、节假日禁止排工作班"
      description="选择员工、日期和一份日历，先生成逐日预览，核对无误后保存并另行启用。已维护的节假日/调休优先，其次日历特殊日期，再按周/月固定休息。启用后检查手工、循环排班和已引用班次的修改，冲突整批不保存；休息班允许。日历依据变化须重新核对并另存版本，停止旧版本后可启用新版本。跨夜班须有明确启用的排班日归属方案。也可单独启用休息日、节假日有已批准加班时只能排休息班，正常工作日不受此项限制；只认未取消、来源可核对的申请，排班和最终批准均检查，跨夜加班须明确审批加班归属。旧版本不自动加上此项。旧开关不自动生效；不联网同步节假日、不自动排班，日报和工资算法沿用原规则。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton onClick={() => { reset(); setOpen(true) }}>核对并保存日历限制版本</AttendanceWriteButton>
    <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '规则与日历', render: (_, r) => `${r.name} · 第${r.version}版 · ${r.calendar_name}` },
      { title: '日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Space direction="vertical"><Tag>{r.data_issue ? '资料待核对' : r.state === 'enabled' ? r.basis_issue ? '已启用·依据待核对' : '已启用' : r.state === 'stopped' ? '已停止' : '尚未启用'}</Tag>{(r.data_issue || r.basis_issue) && <span>{r.data_issue || r.basis_issue}</span>}</Space> },
      { title: '操作', render: (_, r) => <Space><Button disabled={!!r.data_issue} onClick={() => void read(r.id)}>查看逐日依据</Button><AttendanceWriteButton disabled={!!r.data_issue || (r.state !== 'enabled' && !!r.basis_issue)} onClick={() => { setReason(''); setTarget({ row: r, action: r.state === 'enabled' ? 'stopped' : 'enabled' }) }}>{r.state === 'enabled' ? '停止日历限制' : '启用日历限制'}</AttendanceWriteButton></Space> },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map((e, i) => <span key={i}>{e.action === 'enabled' ? '启用' : '停止'} · {e.at} · 操作账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal title="核对日历限制的逐日安排" width={900} open={open} onCancel={() => { reset(); setOpen(false) }} footer={<Space><Button onClick={() => { reset(); setOpen(false) }}>返回</Button><Button loading={busy} onClick={() => void generate()}>生成逐日预览</Button><AttendanceWriteButton type="primary" disabled={!preview || busy} onClick={() => void save()}>核对无误，保存版本</AttendanceWriteButton></Space>}>
      <Form form={form} layout="vertical" onValuesChange={reset} disabled={busy}>
        <Form.Item name="source_id" label="合规规则" rules={[{ required: true }]}><Select options={sources.filter(s => s.rest_day_no_rest_shift || s.holiday_no_rest_shift || s.ot_day_rest_only).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="calendar_id" label="明确使用的工作日历" rules={[{ required: true }]}><Select options={calendars.map(c => ({ value: c.id, label: c.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
      {preview && <Table<Day> rowKey="date" size="small" dataSource={preview.days} columns={dayColumns} />}
    </AttendanceWriteModal>
    <Modal title="已保存版本的逐日依据" width={900} open={!!saved} onCancel={() => setSaved(null)} footer={<Button onClick={() => setSaved(null)}>返回</Button>}><Table<Day> rowKey="date" size="small" dataSource={saved?.days ?? []} columns={dayColumns} /></Modal>
    <AttendanceWriteModal title={target?.action === 'enabled' ? '启用日历限制' : '停止日历限制'} open={!!target} onCancel={() => setTarget(null)} onOk={() => void act()} confirmLoading={busy} okText="确认操作" cancelText="返回">
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="日历限制操作原因" placeholder="请填写操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export const ScheduleCalendarVersionPanel = withCompanyAttendanceScope(ScheduleCalendarVersionPanelContent)
