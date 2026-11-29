import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Descriptions, Form, Input, Modal, Select, Space, Table, Tag } from 'antd'
import { api, ApiError } from '../api/client'
import { ErrorState } from './States'

type Scheme = { id: number; name: string; digest: string; last_event_id: number; state: string; employee_ids: number[]; start_date: string; end_date: string }
type Body = { version_id: number; expected_digest: string; expected_event_id: number; employee_ids: number[]; start_date: string; end_date: string }
const labels = { actual_minutes: '原日报实际出勤', punch_work_minutes: '班内有打卡的时长', outing_coverage_minutes: '外出扣除请假后的时长', overlap_minutes: '重复覆盖', outing_non_overlap_minutes: '仅外出覆盖的时长', outing_minutes: '既有外出单列' }
type Metrics = { [K in keyof typeof labels]: number | null }
type Day = Metrics & { date: string; status: string; issues: string[]; intervals?: { work: number[][]; punch: number[][]; outing: number[][]; overlap: number[][]; outing_non_overlap: number[][] }; calculation?: { candidate_minutes: number; after_cap_minutes: number; after_step_minutes: number; trial_minutes: number; reason: string }; selected_cards?: { id: number; source: string; side: string; minute: number }[]; source_references?: { instance_id: number; verified: boolean; status: string }[]; leave_sources?: number[]; original_exceptions?: { late_minutes: number; early_leave_minutes: number; is_missing_punch: boolean; is_absent: boolean } }
type Item = { employee_id: number; employee_name: string; employee_no: string; status: string; totals: Metrics | null; days: Day[] }
type Result = { preview_only: boolean; algorithm: string; scheme: { id: number; name: string; digest: string; event_id: number }; employee_ids: number[]; start_date: string; end_date: string; input_digest: string; as_of: string; message: string; totals: Metrics | null; items: Item[] }
const endpoint = '/v1/attendance/outing-execution/punch-overlap-preview'
const notice = '时段覆盖核对，尚未改变出勤和异常。仅外出覆盖的时长不能直接加到出勤时长；原实际出勤可能含班外时段，不能与参数后的外出单列分钟直接相加。缺卡等资料不明时待核对，不改变日报、工资或调休。'
const clock = (m: number) => `${Math.floor(m / 60).toString().padStart(2, '0')}:${(m % 60).toString().padStart(2, '0')}`
const spans = (v?: number[][]) => v?.length ? v.map(([a, b]) => `${clock(a)}至${clock(b)}`).join('、') : '无'
const keys = Object.keys(labels) as (keyof Metrics)[]
const sameIds = (a: number[], b: number[]) => JSON.stringify([...a].sort((x, y) => x - y)) === JSON.stringify([...b].sort((x, y) => x - y))
function matches(value: Result, body: Body) {
  return !!value && value.preview_only === true && value.algorithm === 'outing-punch-overlap-preview-v1'
    && value.scheme?.id === body.version_id && value.scheme.digest === body.expected_digest && value.scheme.event_id === body.expected_event_id
    && value.start_date === body.start_date && value.end_date === body.end_date
    && Array.isArray(value.employee_ids) && sameIds(value.employee_ids, body.employee_ids)
    && Array.isArray(value.items) && value.items.every(r => r && typeof r.employee_id === 'number') && sameIds(value.items.map(r => r.employee_id), body.employee_ids)
    && /^[a-f0-9]{64}$/.test(value.input_digest)
}

function OutingPunchOverlapPanelContent({ employees, candidatesReady }: { employees: { id: number; name: string }[]; candidatesReady: boolean }) {
  const [open, setOpen] = useState(false); const [loaded, setLoaded] = useState(false); const [busy, setBusy] = useState(false)
  const [schemes, setSchemes] = useState<Scheme[]>([]); const [result, setResult] = useState<Result | null>(null)
  const [error, setError] = useState<unknown>(null); const [hint, setHint] = useState<string | null>(null)
  const [form] = Form.useForm(); const revision = useRef(0); const loadRevision = useRef(0); const lastBody = useRef<Body | null>(null)
  const reset = () => { revision.current += 1; lastBody.current = null; setResult(null); setError(null); setHint(null) }
  const load = async () => {
    const current = ++loadRevision.current; reset(); setLoaded(false); setSchemes([])
    try {
      const value = await api.get<Scheme[]>('/v1/attendance/outing-execution')
      if (loadRevision.current === current) { setSchemes(value.filter(v => v.state === 'enabled' && v.last_event_id > 0)); setLoaded(true) }
    } catch (e) { if (loadRevision.current === current) setError(e) }
  }
  useEffect(() => () => { revision.current += 1; loadRevision.current += 1 }, [])
  useEffect(() => { if (!candidatesReady) reset() }, [candidatesReady])
  useEffect(() => {
    if (!open || !result || !lastBody.current) return
    const current = revision.current; const body = lastBody.current
    const expire = () => { reset(); setHint('请重新生成重叠核对，旧结果已清除。') }
    const check = async () => {
      try {
        const next = await api.post<Result>(endpoint, body)
        if (current === revision.current && (!matches(next, body) || next.input_digest !== result.input_digest)) {
          reset(); setHint('核对依据已变化，旧结果已清除，请重新读取方案并生成。')
        }
      } catch (e) { if (current === revision.current) { reset(); setError(e) } }
    }
    const timer = window.setInterval(() => void check(), 30000)
    window.addEventListener('focus', expire)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', expire) }
  }, [open, result])
  const run = async () => {
    const value = await form.validateFields().catch(() => null); if (!value) return
    reset(); const scheme = schemes.find(v => v.id === value.version_id)
    if (!loaded || !candidatesReady || !scheme) { setHint('请完整读取员工名单，并选择一份已启用的计时方案。'); return }
    const body: Body = { ...value, expected_digest: scheme.digest, expected_event_id: scheme.last_event_id }
    const current = revision.current; setBusy(true)
    try {
      const next = await api.post<Result>(endpoint, body)
      if (current !== revision.current) return
      if (!matches(next, body)) throw new ApiError(422, { code: 'OUTING_OVERLAP_UNVERIFIED', message: '返回的方案、员工或日期与本次选择不一致，旧结果已清除，请重新核对。' })
      lastBody.current = body; setResult(next)
    } catch (e) { if (current === revision.current) setError(e) }
    finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
    <Button onClick={() => { form.resetFields(); setOpen(true); void load() }}>外出与打卡重叠核对</Button>
    <Modal width={1250} title="外出与打卡重叠核对（只读）" open={open} footer={null} onCancel={() => { reset(); loadRevision.current += 1; setOpen(false) }}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert showIcon type="info" message={notice} />
        {!candidatesReady && <Alert type="warning" message="员工名单尚未完整读取，请先重试员工名单。" />}
        <Form form={form} layout="vertical" onValuesChange={reset}>
          <Form.Item name="version_id" label="明确已启用的外出计时方案" rules={[{ required: true }]}>
            <Select options={schemes.map(s => ({ value: s.id, label: `${s.name}（${s.start_date}至${s.end_date}）` }))} />
          </Form.Item>
          <Form.Item name="employee_ids" label="核对员工" rules={[{ required: true }]}><Select mode="multiple" maxCount={200} optionFilterProp="label" disabled={!candidatesReady} options={employees.map(e => ({ value: e.id, label: e.name }))} /></Form.Item>
          <Space align="start">
            <Form.Item name="start_date" label="核对开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
            <Form.Item name="end_date" label="核对结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
          </Space>
        </Form>
        <Space><Button type="primary" disabled={!loaded || !candidatesReady || schemes.length === 0} loading={busy} onClick={() => void run()}>生成只读重叠核对</Button><Button disabled={busy} onClick={() => { form.resetFields(); void load() }}>重新读取计时方案</Button></Space>
        {loaded && schemes.length === 0 && <Alert type="warning" message="没有可用的已启用外出计时方案，请先在原入口核对方案；本页不会自动启用。" />}
        {hint && <Alert type="warning" message={hint} />}
        {error != null && <ErrorState error={error} onRetry={() => void load()} />}
        {result && <>
          <Alert type="info" message={result.message} description={`方案：${result.scheme.name}；本次只读时间：${result.as_of}`} />
          <Descriptions size="small" title="所选范围合计（分钟，彼此独立）" items={keys.map(k => ({ key: k, label: labels[k], children: result.totals ? result.totals[k] : '待核对，不提供完整合计' }))} />
          <Table<Item> size="small" rowKey="employee_id" dataSource={result.items} columns={[
            { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` },
            { title: '结果', render: (_, r) => <Tag>{r.status === 'ready' ? '覆盖已核对，未改变出勤' : '资料待核对'}</Tag> },
          ]} expandable={{ expandedRowRender: r => <Table<Day> size="small" rowKey="date" pagination={false} dataSource={r.days} scroll={{ x: 1100 }} columns={[
            { title: '排班日期', dataIndex: 'date' }, ...keys.map(k => ({ title: `${labels[k]}（分钟）`, render: (_: unknown, d: Day) => d[k] ?? '待核对' })),
            { title: '依据与说明', render: (_, d) => <Space direction="vertical">
              {d.issues.map((s, i) => <span key={i}>{s}</span>)}
              {d.status === 'ready' && <><span>排班工作时段（已扣休息）：{spans(d.intervals?.work)}</span><span>班内打卡：{spans(d.intervals?.punch)}；外出扣除请假后的时长：{spans(d.intervals?.outing)}</span><span>重复：{spans(d.intervals?.overlap)}；仅外出覆盖的时长：{spans(d.intervals?.outing_non_overlap)}，不能直接加到出勤时长</span>
                <span>单独计时的计算过程：原始时长{d.calculation?.candidate_minutes}，封顶后{d.calculation?.after_cap_minutes}，取整后{d.calculation?.after_step_minutes}，最终{d.calculation?.trial_minutes}分钟；{d.calculation?.reason}</span>
                <span>普通出勤所选卡：{d.selected_cards?.map(c => `卡${c.id} ${c.side === 'punch_in' ? '上班' : '下班'}${clock(c.minute)}`).join('、')}</span>
                <span>批准来源：{d.source_references?.map(s => `审批${s.instance_id}${s.status === 'cancelled' ? '（已取消）' : ''}`).join('、') || '无'}；扣假来源：{d.leave_sources?.join('、') || '无'}</span>
                <span>原迟到{d.original_exceptions?.late_minutes}分、早退{d.original_exceptions?.early_leave_minutes}分；{d.original_exceptions?.is_missing_punch ? '缺卡' : '不缺卡'}，本次未改异常</span></>}
            </Space> },
          ]} /> }} />
        </>}
      </Space>
    </Modal>
  </Space>
}

export const OutingPunchOverlapPanel = withCompanyAttendanceScope(OutingPunchOverlapPanelContent)
