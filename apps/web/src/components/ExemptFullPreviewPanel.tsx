import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form, Input, Select, Space, Table, Typography } from 'antd'
import { api, ApiError } from '../api/client'
import { ErrorState } from './States'
type Version = { id: number; version: number; source_id: number; attendance_policy: { punch_exempt: boolean; leave_type_keys: string[] } | null; employee_ids: number[]; effective_from: string; effective_to: string; digest: string; state: string }
type Plan = { id: number; digest: string; snapshot: { scenario: string; method: string; name: string } }
type Result = { basis_digest: string; message: string; complete: boolean; total_candidate_minutes: number | null; rows: { employee_id: number; date: string; issues: string[]; scheduled_minutes?: number; exempt_leave_minutes?: number; deducted_leave_minutes?: number; punch_work_minutes?: number | null; candidate_minutes: number | null; full_attendance_candidate: boolean | null; rest_day?: boolean }[] }
const base = '/v1/attendance/exempt-review-versions'
function ExemptFullPreviewPanelContent({ employees, candidatesReady }: { employees: { id: number; name: string }[]; candidatesReady: boolean }) {
 const [form] = Form.useForm(); const [versions, setVersions] = useState<Version[]>([]); const [plans, setPlans] = useState<Plan[]>([])
 const [ready, setReady] = useState(false); const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null); const [result, setResult] = useState<Result | null>(null)
 const serial = useRef(0); const listSerial = useRef(0); const current = useRef<{ body: object; result: Result; generation: number } | null>(null)
 const clear = () => { serial.current += 1; current.current = null; setResult(null); setBusy(false); setError(null) }
 const load = async () => { const n = ++listSerial.current; clear(); setReady(false); setVersions([]); setPlans([])
  try { const [v, p] = await Promise.all([api.get<Version[]>(base), api.get<Plan[]>('/v1/attendance/settings/day-policies')]); if (n === listSerial.current) { setVersions(v); setPlans(p.filter(x => x.snapshot.scenario === 'exempt' && x.snapshot.method === 'schedule_day')); setReady(true) } }
  catch (e) { if (n === listSerial.current) setError(e) }
 }
 useEffect(() => { void load(); return () => { serial.current += 1; listSerial.current += 1; current.current = null } }, [])
 useEffect(() => { if (!candidatesReady) clear() }, [candidatesReady])
 useEffect(() => {
  const focus = () => { if (current.current) { clear(); setError(new ApiError(422, { code: 'EXEMPT_PREVIEW_REVIEW', message: '切回窗口后请重新生成全勤预估' })) } }
  const timer = window.setInterval(() => { const old = current.current; if (!old) return
   void api.post<Result>(`${base}/full-preview`, old.body).then(next => { if (old === current.current && next.basis_digest !== old.result.basis_digest) { clear(); setError(new ApiError(422, { code: 'EXEMPT_PREVIEW_REVIEW', message: '资料已变化，请重新生成全勤预估' })) } }).catch(e => { if (old === current.current) { clear(); setError(e) } })
  }, 30000)
  window.addEventListener('focus', focus); return () => { window.clearInterval(timer); window.removeEventListener('focus', focus) }
 }, [])
 const generate = async () => {
  const values = await form.validateFields(); clear(); if (!ready || !candidatesReady) return
  const v = versions.find(x => x.id === values.version_id); const p = plans.find(x => x.id === values.day_version_id)
  if (!v || v.state !== 'review_only' || !v.attendance_policy || !p) { setError(new ApiError(422, { code: 'EXEMPT_PREVIEW_REVIEW', message: '请重新选择带全勤参数的有效版本和归属草稿' })); return }
  const body = { ...values, expected_digest: v.digest, expected_day_digest: p.digest }; const n = serial.current; setBusy(true)
  try { const next = await api.post<Result>(`${base}/full-preview`, body); if (n === serial.current) { setResult(next); current.current = { body, result: next, generation: n } } }
  catch (e) { if (n === serial.current) setError(e) } finally { if (n === serial.current) setBusy(false) }
 }
 const metric = (n?: number | null) => n == null ? '—' : `${n} 分钟`
 return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
  <Alert type="info" showIcon message="豁免全勤只读预览" description="选择带新参数的版本和考勤豁免排班日归属草稿。预估结果不写入日报、不消除正式异常；请假申请和额度照常保留，休息班不补工时，不自动产生加班或改变工资。" />
  <Button onClick={() => void load()}>重新读取全勤版本与归属草稿</Button>
  <Form form={form} layout="vertical" onValuesChange={() => clear()}>
   <Form.Item name="version_id" label="全勤设置存档" rules={[{ required: true }]}><Select disabled={!ready} options={versions.filter(v => v.state === 'review_only' && v.attendance_policy).map(v => ({ value: v.id, label: `原设置编号${v.source_id} · 第${v.version}版` }))} /></Form.Item>
   <Form.Item name="day_version_id" label="考勤豁免排班日归属草稿" rules={[{ required: true }]}><Select disabled={!ready} options={plans.map(p => ({ value: p.id, label: `${p.snapshot.name}（#${p.id}）` }))} /></Form.Item>
   <Form.Item name="employee_ids" label="核对员工" rules={[{ required: true }]}><Select mode="multiple" maxCount={200} disabled={!candidatesReady} optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
   <Form.Item name="start_date" label="预览开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
   <Form.Item name="end_date" label="预览结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
   <Button loading={busy} disabled={!ready || !candidatesReady} onClick={() => void generate()}>生成全勤预估</Button>
  </Form>
  {Boolean(error) && <ErrorState error={error} onRetry={() => void load()} />}
  {result && <><Alert type={result.complete ? 'info' : 'warning'} message={result.complete ? `本次预估合计 ${result.total_candidate_minutes} 分钟，尚未生效` : '部分资料待核对，不提供完整合计'} description={result.message} />
   <Table rowKey={r => `${r.employee_id}:${r.date}`} size="small" dataSource={result.rows} columns={[
    { title: '员工', render: (_, r) => employees.find(e => e.id === r.employee_id)?.name ?? `员工编号${r.employee_id}` }, { title: '排班日期', dataIndex: 'date' },
    { title: '排班净工时', render: (_, r) => metric(r.scheduled_minutes) }, { title: '豁免请假覆盖', render: (_, r) => metric(r.exempt_leave_minutes) }, { title: '仍扣请假', render: (_, r) => metric(r.deducted_leave_minutes) },
    { title: '班内有打卡的时长', render: (_, r) => metric(r.punch_work_minutes) }, { title: '预估出勤', render: (_, r) => metric(r.candidate_minutes) },
    { title: '核对结果', render: (_, r) => r.issues.length ? <Typography.Text type="warning">{r.issues.join('；')}</Typography.Text> : r.rest_day ? '休息班，不补工时' : r.full_attendance_candidate ? '预计按排班计全勤' : '预计未达到排班全勤' },
   ]} />
  </>}
 </Space>
}

export const ExemptFullPreviewPanel = withCompanyAttendanceScope(ExemptFullPreviewPanelContent)
