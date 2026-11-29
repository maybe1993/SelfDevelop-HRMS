import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useRef, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'
type Day = { date: string; actual_minutes: number | null; application_minutes: number; merged_minutes: number; actual_state: string; issues: string[] }
type Row = { employee_id: number; employee_name: string; employee_no: string; status: string; actual_minutes: number; application_minutes: number; overlap_minutes: number; known_minutes: number; total_minutes: number | null; threshold_minutes: number; known_hours: string; threshold_hours: string; known_exceeded: boolean; issues: string[]; days: Day[] }
type Result = { preview_only: boolean; as_of: string; source_name: string; period_name: string; input_digest: string; items: Row[]; message: string }
function OvertimeCapPreviewPanelContent({ employees, sources, periods }: {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; ot_block_hours: number | null }[]
  periods: { id: number; name: string; status: string }[]
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const [error, setError] = useState<unknown>(null)
  const revision = useRef(0)
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const reset = () => { revision.current += 1; setResult(null); setError(null) }
  const run = async () => {
    const values = await form.validateFields(); const current = revision.current
    setBusy(true); setResult(null); setError(null)
    try {
      const value = await api.post<Result>('/v1/attendance/settings/overtime-cap-preview', values)
      if (current === revision.current) {
        if (!value.preview_only) throw new Error('核对结果标记无法确认，请刷新后重试')
        setResult(value)
      }
    } catch (e) { if (current === revision.current) setError(e); message.error(e instanceof Error ? e.message : '核对失败，请重试') }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="周期加班上限核对（只读预览）" description="选择员工和一个完整考勤周期，核对实际加班原始时段与有效待批、已批申请合并后的时段，重叠只计一次，不使用工资取整或单日封顶后的分钟。没有可靠原始时段、日报过期或归属不明时显示待核对。只显示截至本次核对的情况，不预测未提交加班；未来日期只计有效申请。预览不保存或启用版本，不强制拦截排班、申请或审批。" />
    <Button onClick={() => { reset(); setOpen(true) }}>核对周期加班上限</Button>
    <Modal title="核对周期加班上限（最多200名员工）" width={1100} open={open} onCancel={() => { reset(); setOpen(false) }} footer={<Space><Button onClick={() => { reset(); setOpen(false) }}>返回</Button><Button type="primary" loading={busy} onClick={() => void run()}>生成核对预览</Button></Space>}>
      <Form form={form} layout="vertical" onValuesChange={reset} disabled={busy}>
        <Form.Item name="source_id" label="上限来源" rules={[{ required: true }]}><Select options={sources.filter(s => s.ot_block_hours != null && s.ot_block_hours > 0).map(s => ({ value: s.id, label: s.name }))} /></Form.Item>
        <Form.Item name="period_id" label="明确使用的考勤周期" rules={[{ required: true }]}><Select options={periods.filter(p => p.status === 'active').map(p => ({ value: p.id, label: p.name }))} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="完整周期开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="完整周期结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
      {error ? <ErrorState error={error} onRetry={() => void run()} /> : null}
      {result && <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" message={`截至 ${result.as_of} · ${result.period_name} · ${result.source_name}`} description={result.message} />
        <p>以下分钟均为已核对部分。待核对时不提供完整合计；已知部分超过上限也会另行提示。等于上限不算超过。</p>
        <Table<Row> size="small" rowKey="employee_id" dataSource={result.items} columns={[
          { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` },
          { title: '已核对实际分钟', dataIndex: 'actual_minutes' },
          { title: '已核对申请分钟', dataIndex: 'application_minutes' },
          { title: '重复分钟', dataIndex: 'overlap_minutes' },
          { title: '合并去重分钟', render: (_, r) => r.total_minutes == null ? `至少 ${r.known_minutes}，待核对` : r.total_minutes },
          { title: '上限分钟', dataIndex: 'threshold_minutes' },
          { title: '核对结果', render: (_, r) => <Space direction="vertical"><Tag>{r.status === 'needs_review' ? '资料待核对' : r.status === 'exceeded' ? '当前已知加班超过上限' : '当前已知加班未超过上限'}</Tag>{r.status === 'needs_review' && r.known_exceeded && <span>已核对部分已经超过上限</span>}{r.issues.map((x, i) => <span key={i}>{x}</span>)}</Space> },
        ]} expandable={{ expandedRowRender: r => <Table<Day> rowKey="date" size="small" dataSource={r.days} columns={[
          { title: '归属日期', dataIndex: 'date' }, { title: '实际分钟', render: (_, d) => d.actual_minutes == null ? '待核对' : d.actual_minutes },
          { title: '申请分钟', dataIndex: 'application_minutes' }, { title: '已核对去重合计分钟', dataIndex: 'merged_minutes' },
          { title: '说明', render: (_, d) => d.issues.join('；') || (d.actual_state === 'not_yet_occurred' ? '尚未发生实际加班，只计有效申请' : d.actual_state === 'outside_employment' ? '不在在职日期内' : '已核对原始时段') },
        ]} /> }} />
      </Space>}
    </Modal>
  </Space>
}

export const OvertimeCapPreviewPanel = withCompanyAttendanceScope(OvertimeCapPreviewPanelContent)
