import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api, ApiError } from '../api/client'
import { ErrorState } from './States'
type Plan = { id: number; version: number; digest: string; effective_from: string; effective_to: string; snapshot: { name: string; scenario: string; method: string } }
type Review = { id: number; version: number; digest: string; source_id: number; snapshot_verified: boolean; state: string; snapshot: { name: string; kind: string }; employee_ids: number[]; effective_from: string; effective_to: string }
type Source = { id: number; name: string; kind: string; status: string }
type MinuteTrial = { candidate_minutes: number; after_cap_minutes: number; after_step_minutes: number; trial_minutes: number; reduced_minutes: number; threshold_met: boolean; reason: string }
type Day = { minute_trial?: MinuteTrial | null; date: string; status: string; candidate_minutes: number | null; covered_minutes: number | null; deducted_leave_minutes: number | null; issues: string[]; intervals: number[][]; work_intervals?: number[][]; sources: { record_id: number; instance_id: number; kind: string; status: string; verified: boolean; detail?: { time_mode?: string; date?: string; start_date?: string; end_date?: string; start_time?: string; end_time?: string } | null }[]; leave_sources: number[]; overtime_sources: number[] }
type Row = { trial_total_minutes?: number | null; employee_id: number; employee_name: string; employee_no: string; status: string; total_minutes: number | null; days: Day[] }
type Result = { trial_only?: boolean; algorithm?: string; business_type?: string; preview_only: boolean; as_of: string; input_digest: string; message: string; plan_name: string; plan_version: number; source_name: string; source_settings: { min_minutes: number | null; step_minutes: number | null; max_minutes: number | null; punch_required: boolean; count_rest_days: boolean }; rule_version?: { id: number; version: number; digest: string; employee_ids: number[]; effective_from: string; effective_to: string }; items: Row[] }
const clock = (m: number) => `${Math.floor(m / 60).toString().padStart(2, '0')}:${(m % 60).toString().padStart(2, '0')}`
const spans = (v?: number[][]) => v?.length ? v.map(([a, b]) => `${clock(a)}至${clock(b)}`).join('、') : '无'
function PublicOutingPreviewPanelContent({ employees, candidatesReady, sources, byVersion: requestedByVersion = false, trip: requestedTrip = false, trial = false }: { trial?: boolean; trip?: boolean; byVersion?: boolean; employees: { id: number; name: string }[]; candidatesReady: boolean; sources: Source[] }) {
  const [trialType, setTrialType] = useState<string | null>(null)
  const trip = trial ? trialType === 'business_trip' : requestedTrip
  const byVersion = requestedByVersion || trip || trial
  const label = trial && !trialType ? '公出' : trip ? '出差' : '外出'
  const entry = trial ? '公出参数试算' : trip ? '出差覆盖时段预览' : byVersion ? '按规则存档预览' : '核对公出覆盖时段'
  const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false)
  const [reviews, setReviews] = useState<Review[]>([])
  const endpoint = trial ? '/v1/attendance/public-outing-rule-versions/minute-trial' : trip ? '/v1/attendance/public-outing-rule-versions/trip-preview' : byVersion ? '/v1/attendance/public-outing-rule-versions/preview' : '/v1/attendance/settings/public-outing-preview'
  const [plans, setPlans] = useState<Plan[]>([]); const [loaded, setLoaded] = useState(false)
  const [result, setResult] = useState<Result | null>(null); const [error, setError] = useState<unknown>(null); const [notice, setNotice] = useState<string | null>(null)
  const loadRevision = useRef(0); const revision = useRef(0); const lastValues = useRef<object | null>(null); const [form] = Form.useForm()
  const reset = () => { revision.current += 1; lastValues.current = null; setResult(null); setError(null); setNotice(null) }
  const loadPlans = async () => {
    setLoaded(false); setPlans([]); setReviews([]); reset(); const current = ++loadRevision.current
    try {
      const rows = await api.get<Plan[]>('/v1/attendance/settings/day-policies')
      const versions = byVersion ? await api.get<Review[]>('/v1/attendance/public-outing-rule-versions') : []
      if (current !== loadRevision.current) return
      setPlans(rows.filter(p => trial || p.snapshot.scenario === (trip ? 'business_trip' : 'outing') && p.snapshot.method === 'schedule_day'))
      setReviews(versions.filter(v => v.snapshot_verified && v.state === 'review_only' && (trial || v.snapshot.kind === (trip ? 'trip' : 'outing')))); setLoaded(true)
    } catch (e) { if (current === loadRevision.current) setError(e) }
  }
  useEffect(() => () => { revision.current += 1; loadRevision.current += 1 }, [])
  useEffect(() => { if (!candidatesReady) reset() }, [candidatesReady])
  useEffect(() => {
    if (!open || !result) return
    const current = revision.current
    const invalidate = () => { reset(); setNotice('预览需要重新核对，请再次生成结果。') }
    const check = async () => {
      try { const next = await api.post<Result>(endpoint, lastValues.current)
        if (revision.current === current && (!next.preview_only || (trial && (next.trial_only !== true || next.algorithm !== 'public-outing-minute-trial-v1' || next.business_type !== trialType)) || (trip && next.business_type !== 'business_trip') || (byVersion && (next.rule_version?.id !== result.rule_version?.id || next.rule_version?.digest !== result.rule_version?.digest)) || next.input_digest !== result.input_digest)) { reset(); setNotice('预览依据已变化，旧结果已清除，请重新核对。') }
      } catch (e) { if (revision.current === current) { reset(); setError(e) } }
    }
    const timer = window.setInterval(() => void check(), 30000)
    window.addEventListener('focus', invalidate)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', invalidate) }
  }, [open, result])
  const run = async () => {
    const values = await form.validateFields(); const selected = plans.find(p => p.id === values.version_id && (!trial || p.snapshot.scenario === trialType && p.snapshot.method === 'schedule_day'))
    reset(); if (!selected || !loaded || !candidatesReady) { setNotice('名单或归属版本未完整加载，请重新加载。'); return }
    const review = reviews.find(r => r.id === values.rule_version_id)
    if (byVersion && !review) { setNotice(`请重新加载并选择一份有效的${label}规则存档。`); return }
    const current = revision.current
    const body = byVersion ? { ...(trial ? { business_type: trialType } : {}), rule_version_id: review!.id, expected_rule_digest: review!.digest, day_version_id: selected.id, expected_day_digest: selected.digest, employee_ids: values.employee_ids, start_date: values.start_date, end_date: values.end_date } : { ...values, expected_digest: selected.digest }
    setBusy(true)
    try { const value = await api.post<Result>(endpoint, body)
      if (current === revision.current) { if (!value.preview_only || (trial && (value.trial_only !== true || value.algorithm !== 'public-outing-minute-trial-v1' || value.business_type !== trialType)) || (trip && value.business_type !== 'business_trip') || (byVersion && (value.rule_version?.id !== review!.id || value.rule_version?.digest !== review!.digest))) throw new ApiError(422, { code: 'PREVIEW_VERSION_UNVERIFIED', message: '只读预览或所选版本标记无法核对，请重新加载版本后重试' }); lastValues.current = body; setResult(value) }
    } catch (e) { if (current === revision.current) setError(e) }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message={trial ? "公出固定参数试算（只读）" : trip ? "出差覆盖时段预览（只读）" : byVersion ? "按规则存档预览（只读）" : "公出覆盖时段核对（只读预览）"} description={trial ? "选择类型和已保存的规则版本，逐人逐日对照原始时长、上限处理、计时单位及最低起算时长。只做试算，不启用、不改变考勤或工资。" : trip ? "连续申报出差与各日排班工作时间重合的部分，扣除已核实的批准请假并合并重叠出差。跨夜班、休息日、旧日期单、外出重叠或来源不明先待核对；不改变考勤、工资。" : "当天外出与排班工作时间重合的部分，扣除已核实的批准请假、合并重叠。不改变考勤、缺卡、工资或调休。本入口不计算出差，跨夜、休息日或来源不明时待核对。"} />
    <Button disabled={!candidatesReady} onClick={() => { reset(); setOpen(true); void loadPlans() }}>{entry}</Button>
    <Modal title={trial ? "公出参数试算（最多200名员工、31天）" : trip ? "出差覆盖时段预览（最多200名员工、31天）" : byVersion ? "按规则存档预览（最多200名员工、31天）" : "公出覆盖时段核对（最多200名员工、31天）"} width={1160} open={open} onCancel={() => { reset(); setOpen(false) }} footer={<Space><Button onClick={() => { reset(); setOpen(false) }}>返回</Button><Button disabled={!loaded || !candidatesReady || (trial && !trialType)} loading={busy} type="primary" onClick={() => void run()}>{trial ? '生成参数试算' : trip ? '生成出差预览' : '生成公出预览'}</Button></Space>}>
      <Alert showIcon type="info" message="所选归属版本仅用于本次预览，尚未用于重算" description={`没有版本时，请先在统一“跨天归属”入口保存${label}的排班日归属方案。保存即可预览，无须启用。预览每30秒复核依据，切回窗口需重新生成。`} />
      {byVersion && <Alert type="info" message={`每次明确选一份${label}规则存档；员工和日期须在版本范围内。来源变化需重新核对，不自动选版或启用，旧原规则预览保持原样。`} />}
      <Button loading={busy} onClick={() => void loadPlans()}>{byVersion ? '重新加载核对与归属版本' : '重新加载归属版本'}</Button>
      <Form name={trial ? "public-minute-trial" : trip ? "public-trip-preview" : byVersion ? "public-outing-version-preview" : "public-outing-source-preview"} form={form} layout="vertical" disabled={busy} onValuesChange={changed => { reset(); if (trial && 'business_type' in changed) { setTrialType(changed.business_type); form.resetFields(['version_id', 'rule_version_id']) } }}>
        {trial && <Form.Item name="business_type" label="本次试算的公出类型" rules={[{ required: true }]}><Select options={[{ value: 'outing', label: '外出' }, { value: 'business_trip', label: '出差' }]} /></Form.Item>}
        <Form.Item name="version_id" label={`本次预览的${label}归属版本`} rules={[{ required: true }]}><Select options={plans.filter(p => !trial || p.snapshot.scenario === trialType && p.snapshot.method === 'schedule_day').map(p => ({ value: p.id, label: `${p.snapshot.name} · 第${p.version}版 · ${p.effective_from}至${p.effective_to}` }))} /></Form.Item>
        {byVersion ? <Form.Item name="rule_version_id" label={`本次${label}规则存档（只选一份）`} rules={[{ required: true }]}><Select options={reviews.filter(r => !trial || r.snapshot.kind === (trialType === 'business_trip' ? 'trip' : trialType === 'outing' ? 'outing' : '')).map(r => ({ value: r.id, label: `${r.snapshot.name} · 第${r.version}版 · ${r.effective_from}至${r.effective_to}` }))} /></Form.Item> : <Form.Item name="source_id" label="供核对的外出规则（参数不参与计时）" rules={[{ required: true }]}><Select options={sources.filter(s => s.kind === 'outing' && s.status === 'active').map(s => ({ value: s.id, label: s.name }))} /></Form.Item>}
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}><Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
      </Form>
      {notice && <Alert type="warning" showIcon message={notice} />}
      {error ? <ErrorState error={error} onRetry={() => void (loaded ? run() : loadPlans())} /> : null}
      {result && <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" message={`${result.plan_name} · 第${result.plan_version}版 · 截至 ${result.as_of}`} description={result.message} />
        {result.rule_version && <p>公出规则存档 #{result.rule_version.id} · 第{result.rule_version.version}版；范围{result.rule_version.effective_from}至{result.rule_version.effective_to}；本次只读使用，未启用。</p>}
        <p>{result.source_name}：最小{result.source_settings.min_minutes ?? '未设'}分钟，计时单位{result.source_settings.step_minutes ?? '未设'}分钟，最大{result.source_settings.max_minutes ?? '未设'}分钟；含上下班需打卡：{result.source_settings.punch_required ? '是' : '否'}；包含休息日：{result.source_settings.count_rest_days ? '是' : '否'}。{trial ? '预估分钟保持原样；试算另按最小门槛、先封顶再向下取整处理，取整后不足门槛计0。最小空/0为无门槛，计时单位空为不取整，最大空为不限、0为最多0；打卡和休息日标记未用于试算。' : '这些参数均尚未用于本次预估分钟。'}</p>
        <Table<Row> size="small" rowKey="employee_id" dataSource={result.items} columns={[
          { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` }, { title: '完整预估分钟', render: (_, r) => r.total_minutes == null ? '待核对，不提供完整合计' : r.total_minutes }, ...(trial ? [{ title: '完整试算分钟', render: (_: unknown, r: Row) => r.trial_total_minutes == null ? '待核对，不提供完整试算合计' : r.trial_total_minutes }] : []), { title: '结果', render: (_, r) => <Tag>{r.status === 'ready' ? (trial ? '试算已核对，未计入考勤' : '预估已核对，未计入考勤') : '资料待核对'}</Tag> },
        ]} expandable={{ expandedRowRender: r => <Table<Day> rowKey="date" size="small" pagination={false} dataSource={r.days} columns={[
          { title: '排班日期', dataIndex: 'date' }, { title: '预估分钟', render: (_, d) => d.candidate_minutes ?? '待核对' }, ...(trial ? [{ title: '试算步骤', render: (_: unknown, d: Day) => d.minute_trial ? <Space direction="vertical"><span>封顶后：{d.minute_trial.after_cap_minutes}分钟；取整后：{d.minute_trial.after_step_minutes}分钟</span><span>最终试算：{d.minute_trial.trial_minutes}分钟；减少：{d.minute_trial.reduced_minutes}分钟；{d.minute_trial.reason}</span></Space> : '待核对' }] : []), { title: '扣除请假分钟', render: (_, d) => d.deducted_leave_minutes ?? '待核对' },
          { title: '依据与时段', render: (_, d) => <Space direction="vertical"><span>排班工作时段（已扣休息）：{spans(d.work_intervals)}</span><span>{label}覆盖（扣请假前）：{d.covered_minutes ?? '待核对'}分钟；最终时段：{spans(d.intervals)}</span>{d.sources.map(s => <span key={s.record_id}>{s.kind === 'outing' ? '外出' : '出差'} · 审批#{s.instance_id} · {s.kind === 'outing' ? `${s.detail?.date ?? '日期待核对'} ${s.detail?.start_time ?? '待核对'}至${s.detail?.end_time ?? '待核对'}` : s.detail?.time_mode === 'specified' ? `${s.detail.start_date} ${s.detail.start_time}至${s.detail.end_date} ${s.detail.end_time}，申报时刻，未计入实际考勤` : `${s.detail?.start_date ?? '待核对'}至${s.detail?.end_date ?? '待核对'}，仅日期`} · {!s.verified ? '来源待核对' : s.status === 'cancelled' ? '已取消，排除' : '批准来源已核对'}</span>)}<span>请假来源：{d.leave_sources.join('、') || '无'}；加班来源：{d.overtime_sources.join('、') || '无'}，不增加或替代加班分钟</span>{d.issues.map((x, i) => <span key={i}>{x}</span>)}</Space> },
        ]} /> }} />
      </Space>}
    </Modal>
  </Space>
}

export const PublicOutingPreviewPanel = withCompanyAttendanceScope(PublicOutingPreviewPanelContent)
