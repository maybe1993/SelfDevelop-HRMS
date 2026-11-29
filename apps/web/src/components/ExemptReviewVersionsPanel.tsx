import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { AttendanceWriteButton, AttendanceWriteModal } from './AttendanceAccess'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Checkbox, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type Snapshot = { id: number; target_type: string; target_id: number; reason: string | null; no_punch_display: boolean }
type Policy = { punch_exempt: boolean; leave_type_keys: string[]; catalog: { id: number; key: string; name: string }[] }
type Source = { snapshot: Snapshot; digest: string; catalog: Policy['catalog']; catalog_digest: string }
type Row = { attendance_policy: Policy | null; id: number; source_id: number; version: number; snapshot: Snapshot; snapshot_verified: boolean; employee_ids: number[]; effective_from: string; effective_to: string; created_by: number; created_at: string; state: string; message: string }
const base = '/v1/attendance/exempt-review-versions'
const info = '仅供核对，尚未免除考勤异常或改变工时、工资；多份草稿只供对比，不自动选用或启用。日期只界定草稿范围。'
function Parameters({ value }: { value: Snapshot }) {
  return <Descriptions size="small" column={1} items={[
    { key: 'source', label: '原设置编号', children: value.id },
    { key: 'type', label: '原对象类型', children: value.target_type === 'employee' ? '员工' : '直属部门' },
    { key: 'target', label: '原对象编号', children: value.target_id },
    { key: 'reason', label: '保存时的原因', children: value.reason ?? '未填写' },
    { key: 'flag', label: '原隐藏标记', children: `${value.no_punch_display ? '是' : '否'}；仅保留原值，不代表免打卡、隐藏原始打卡或免异常` },
  ]} />
}
function ExemptReviewVersionsPanelContent({ employees, candidatesReady, sources, sourceRevision }: {
  employees: { id: number; name: string }[]; candidatesReady: boolean; sources: { id: number; name: string; }[]; sourceRevision?: string
}) {
  const [listReady, setListReady] = useState(false); const [rows, setRows] = useState<Row[]>([]); const [error, setError] = useState<unknown>(null)
  const [source, setSource] = useState<Source | null>(null); const [sourceError, setSourceError] = useState<unknown>(null)
  const [open, setOpen] = useState(false); const [view, setView] = useState<Row | null>(null); const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false); const generation = useRef(0); const listGeneration = useRef(0); const [form] = Form.useForm(); const { message } = App.useApp()
  const clear = () => { generation.current += 1; setSource(null); setSourceError(null); setBusy(false) }
  const load = async () => { const current = ++listGeneration.current; setListReady(false); setRows([]); setView(null); setError(null); try { const next = await api.get<Row[]>(base); if (listGeneration.current === current) { setRows(next); setListReady(true) } } catch (e) { if (listGeneration.current === current) setError(e) } }
  useEffect(() => { void load(); return () => { generation.current += 1; listGeneration.current += 1 } }, [])
  useEffect(() => { clear() }, [candidatesReady, sourceRevision])
  const readSource = async () => {
    clear(); const id = form.getFieldValue('source_id'); if (!id) return
    const current = generation.current; setBusy(true)
    try { const next = await api.get<Source>(`${base}/sources/${id}`); if (generation.current === current) { if (next.snapshot.id !== id) throw new Error('原设置读取结果不一致，请重新读取'); if (!Array.isArray(next.catalog) || !next.catalog_digest) throw new Error('假别目录未完整读取，请重试'); form.setFieldsValue({ punch_exempt: true, leave_type_keys: next.catalog.map(t => t.key) }); setSource(next) } }
    catch (e) { if (generation.current === current) setSourceError(e) }
    finally { if (generation.current === current) setBusy(false) }
  }
  const close = () => { clear(); setBusy(false); setOpen(false); form.resetFields() }
  const save = async () => {
    const values = await form.validateFields(); if (!source || !candidatesReady || !listReady || saving) return
    setSaving(true)
    try {
      if (typeof values.punch_exempt !== 'boolean' || !Array.isArray(values.leave_type_keys)) throw new Error('请重新读取全勤参数后保存')
      const { punch_exempt, leave_type_keys, ...scope } = values
      const result = await api.post<{ idempotent: boolean }>(base, { ...scope, expected_digest: source.digest, policy: { punch_exempt, leave_type_keys, expected_catalog_digest: source.catalog_digest } })
      close(); await load(); message.success(result.idempotent ? '相同规则存档已存在，本次未重复保存' : '已保存规则存档，未启用豁免')
    } catch (e) { clear(); setSourceError(e); message.error(e instanceof Error ? e.message : '保存失败，请重新读取原设置后核对') }
    finally { setSaving(false) }
  }
  const employeeText = (ids: number[]) => Array.isArray(ids) && ids.length && ids.every(id => Number.isInteger(id) && id > 0) ? ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') : '名单待核对'
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="豁免规则存档" description={info} />
    <Space><AttendanceWriteButton disabled={!candidatesReady || !listReady || saving} onClick={() => { clear(); form.resetFields(); setOpen(true) }}>保存豁免规则存档</AttendanceWriteButton><Button onClick={() => void load()}>刷新规则存档</Button></Space>
    {!candidatesReady && <Alert type="warning" message="员工名单尚未完整读取，请先重试员工名单，再保存规则存档。" />}
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : <Table<Row> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '原设置与版本', render: (_, r) => r.snapshot_verified ? `原设置编号${r.source_id} · 第${r.version}版` : `规则存档 #${r.id} · 资料待核对` },
      { title: '员工', render: (_, r) => employeeText(r.employee_ids) },
      { title: '适用日期', render: (_, r) => `${r.effective_from} 至 ${r.effective_to}` },
      { title: '核对状态', render: (_, r) => <Tag color={r.state === 'needs_review' ? 'orange' : 'blue'}>{r.state === 'needs_review' ? '需要重新核对' : '仅核对，未启用'}</Tag> },
      { title: '操作', render: (_, r) => <Button onClick={() => setView(r)}>查看核对记录</Button> },
    ]} />}
    <AttendanceWriteModal title="保存豁免规则存档" open={open} onCancel={() => { if (!saving) close() }} onOk={() => void save()} okText="保存规则存档" cancelText="返回" confirmLoading={saving} closable={!saving} maskClosable={!saving} okButtonProps={{ disabled: !source || !candidatesReady || !listReady || busy }} cancelButtonProps={{ disabled: saving }}>
      <Alert type="info" showIcon message={info} />
      <Form disabled={saving} form={form} layout="vertical" onValuesChange={changed => { if ('source_id' in changed) clear() }}>
        <Form.Item name="source_id" label="原豁免设置" rules={[{ required: true }]}><Select options={sources.map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="选择员工" rules={[{ required: true }]}><Select disabled={!candidatesReady} mode="multiple" maxCount={200} optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="effective_from" label="适用开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="effective_to" label="适用结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        {source && <><Form.Item name="punch_exempt" valuePropName="checked"><Checkbox>豁免打卡，按排班计预估出勤</Checkbox></Form.Item>
          <Form.Item name="leave_type_keys" label="不扣考勤出勤的假别"><Select mode="multiple" optionFilterProp="label" options={source.catalog.map(t => ({ value: t.key, label: t.name }))} /></Form.Item>
          <Alert type="info" message="默认全选当时启用假别，可逐项取消。申请和额度照常保留，本次只保存全勤预估设置，不改日报或工资。" /></>}
        <Button loading={busy} onClick={() => void readSource()}>读取原设置内容</Button>
      </Form>
      {sourceError ? <ErrorState error={sourceError} onRetry={() => void readSource()} /> : source && <><Alert type="warning" message="请核对以下原内容。这里只存档，不免除异常、不隐藏原始打卡、不补工时。" /><Parameters value={source.snapshot} /></>}
    </AttendanceWriteModal>
    <Modal title="豁免核对记录" open={view != null} onCancel={() => setView(null)} footer={<Button onClick={() => setView(null)}>关闭</Button>}>
      {view && <><Alert showIcon type={view.state === 'needs_review' ? 'warning' : 'info'} message={view.message} description={info} />
        <p>第{view.version}版；员工：{employeeText(view.employee_ids)}；日期：{view.effective_from} 至 {view.effective_to}</p>
        <p>保存账号 #{view.created_by}；保存时间：{view.created_at}</p>
        {view.attendance_policy ? <Alert type="info" message={`全勤预估设置：${view.attendance_policy.punch_exempt ? '豁免打卡' : '按打卡核对'}；豁免假别：${view.attendance_policy.catalog.filter(t => view.attendance_policy?.leave_type_keys.includes(t.key)).map(t => t.name).join('、') || '无'}`} /> : <Alert type="warning" message="旧版本未配置全勤参数，请另存新版本，不会自动升级。" />}
        {view.snapshot_verified ? <Parameters value={view.snapshot} /> : <Alert type="warning" message="记录核对信息或范围异常，暂不能确认内容；原资料未改写。" />}
      </>}
    </Modal>
  </Space>
}

export const ExemptReviewVersionsPanel = withCompanyAttendanceScope(ExemptReviewVersionsPanelContent)
