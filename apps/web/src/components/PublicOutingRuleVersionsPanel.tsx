import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type Snapshot = { id: number; name: string; kind: string; scope_type: string; scope_values: string | null; status: string; min_minutes: number | null; step_minutes: number | null; max_minutes: number | null; punch_required: boolean; count_rest_days: boolean }
type Source = { snapshot: Snapshot; digest: string }
type Row = { id: number; source_id: number; version: number; snapshot: Snapshot; snapshot_verified: boolean; employee_ids: number[]; effective_from: string; effective_to: string; created_by: number; created_at: string; state: string; message: string }
const base = '/v1/attendance/public-outing-rule-versions'
const info = '仅供核对，不用于实际考勤或工资。可在“按规则存档预览”或“出差覆盖时段预览”分别明确选一份对应草稿核对覆盖分钟；原规则预览仍使用原规则。也可在独立“公出参数试算”按固定参数只读对照；可保存多份草稿供比较，系统不会自动采用。'
function Parameters({ value }: { value: Snapshot }) {
  const scope = ({ all: '原规则全体范围', employee: '明确人员', position: '职位', department: '直属部门' } as Record<string, string>)[value.scope_type] ?? '待核对'
  return <Descriptions size="small" column={1} items={[
    { key: 'name', label: '原规则', children: `${value.name}（编号 ${value.id}）` },
    { key: 'kind', label: '类型', children: value.kind === 'trip' ? '出差' : '外出' },
    { key: 'scope', label: '原范围', children: `${scope}${value.scope_values ? `，原编号：${value.scope_values}` : ''}；本版本仍只包含明确选定的员工` },
    { key: 'min', label: '原最小分钟', children: value.min_minutes ?? '未填写' },
    { key: 'step', label: '原计时单位分钟', children: value.step_minutes ?? '未填写' },
    { key: 'max', label: '原最大分钟', children: value.max_minutes ?? '未填写' },
    { key: 'punch', label: '原打卡要求', children: value.punch_required ? '需要' : '不需要' },
    { key: 'rest', label: '原休息日标记', children: value.count_rest_days ? '包含' : '不包含' },
    { key: 'status', label: '保存时原规则状态', children: value.status === 'active' ? '启用' : '待核对' },
  ]} />
}
function PublicOutingRuleVersionsPanelContent({ employees, candidatesReady, sources }: {
  employees: { id: number; name: string }[]; candidatesReady: boolean; sources: { id: number; name: string; status: string }[]
}) {
  const [rows, setRows] = useState<Row[]>([]); const [error, setError] = useState<unknown>(null)
  const [source, setSource] = useState<Source | null>(null); const [sourceError, setSourceError] = useState<unknown>(null)
  const [open, setOpen] = useState(false); const [view, setView] = useState<Row | null>(null); const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false); const generation = useRef(0); const [form] = Form.useForm(); const { message } = App.useApp()
  const clear = () => { generation.current += 1; setSource(null); setSourceError(null); setBusy(false) }
  const load = async () => { setRows([]); setView(null); setError(null); try { setRows(await api.get<Row[]>(base)) } catch (e) { setError(e) } }
  useEffect(() => { void load(); return () => { generation.current += 1 } }, [])
  useEffect(() => { if (!candidatesReady) clear() }, [candidatesReady])
  const readSource = async () => {
    clear(); const id = form.getFieldValue('source_id'); if (!id) return
    const current = generation.current; setBusy(true)
    try { const next = await api.get<Source>(`${base}/sources/${id}`); if (generation.current === current) setSource(next) }
    catch (e) { if (generation.current === current) setSourceError(e) }
    finally { if (generation.current === current) setBusy(false) }
  }
  const close = () => { clear(); setBusy(false); setOpen(false); form.resetFields() }
  const save = async () => {
    const values = await form.validateFields(); if (!source || !candidatesReady || saving) return
    setSaving(true)
    try {
      const result = await api.post<{ idempotent: boolean }>(base, { ...values, expected_digest: source.digest })
      close(); await load(); message.success(result.idempotent ? '相同规则存档已存在，本次未重复保存' : '已保存规则存档，未启用计时')
    } catch (e) { clear(); setSourceError(e); message.error(e instanceof Error ? e.message : '保存失败，请重新读取原规则后核对') }
    finally { setSaving(false) }
  }
  const employeeText = (ids: number[]) => Array.isArray(ids) && ids.length && ids.every(id => Number.isInteger(id) && id > 0) ? ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') : '名单待核对'
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="公出规则规则存档" description={info} />
    <Space><AttendanceWriteButton disabled={!candidatesReady || saving} onClick={() => { clear(); form.resetFields(); setOpen(true) }}>保存公出规则存档</AttendanceWriteButton><Button onClick={() => void load()}>刷新规则存档</Button></Space>
    {!candidatesReady && <Alert type="warning" message="员工名单尚未完整读取，请先重试员工名单，再保存规则存档。" />}
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '原规则与版本', render: (_, r) => r.snapshot_verified ? `${r.snapshot.name} · 第${r.version}版` : `规则存档 #${r.id} · 资料待核对` },
      { title: '员工', render: (_, r) => employeeText(r.employee_ids) },
      { title: '适用日期', render: (_, r) => `${r.effective_from} 至 ${r.effective_to}` },
      { title: '核对状态', render: (_, r) => <Tag color={r.state === 'needs_review' ? 'orange' : 'blue'}>{r.state === 'needs_review' ? '需要重新核对' : '仅核对，未启用'}</Tag> },
      { title: '操作', render: (_, r) => <Button onClick={() => setView(r)}>查看已保存内容</Button> },
    ]} />}
    <AttendanceWriteModal title="保存公出规则规则存档" open={open} onCancel={() => { if (!saving) close() }} onOk={() => void save()} okText="保存规则存档" cancelText="返回" confirmLoading={saving} okButtonProps={{ disabled: !source || !candidatesReady || busy }} cancelButtonProps={{ disabled: saving }}>
      <Alert type="info" showIcon message={info} />
      <Form form={form} layout="vertical" onValuesChange={changed => { if ('source_id' in changed) clear() }}>
        <Form.Item name="source_id" label="原公出规则" rules={[{ required: true }]}><Select options={sources.filter(s => s.status === 'active').map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="选择员工" rules={[{ required: true }]}><Select disabled={!candidatesReady} mode="multiple" maxCount={200} optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="effective_from" label="适用开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="effective_to" label="适用结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Button loading={busy} onClick={() => void readSource()}>读取原规则参数</Button>
      </Form>
      {sourceError ? <ErrorState error={sourceError} onRetry={() => void readSource()} /> : source && <><Alert type="warning" message="请核对以下原参数。这里只存档，不执行起算时长、计时单位和上限、打卡或休息日计时。" /><Parameters value={source.snapshot} /></>}
    </AttendanceWriteModal>
    <Modal title="公出规则已保存内容" open={view != null} onCancel={() => setView(null)} footer={<Button onClick={() => setView(null)}>关闭</Button>}>
      {view && <><Alert showIcon type={view.state === 'needs_review' ? 'warning' : 'info'} message={view.message} description={info} />
        <p>第{view.version}版；员工：{employeeText(view.employee_ids)}；日期：{view.effective_from} 至 {view.effective_to}</p>
        <p>保存账号 #{view.created_by}；保存时间：{view.created_at}</p>
        {view.snapshot_verified ? <Parameters value={view.snapshot} /> : <Alert type="warning" message="保存内容的核对信息或范围异常，暂不能确认参数；原资料未改写。" />}
      </>}
    </Modal>
  </Space>
}

export const PublicOutingRuleVersionsPanel = withCompanyAttendanceScope(PublicOutingRuleVersionsPanelContent)
