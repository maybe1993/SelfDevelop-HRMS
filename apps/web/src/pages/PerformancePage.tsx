import { useEffect, useRef, useState } from 'react'
import { Alert, Card, Form, Input, InputNumber, Select, Space, Table } from 'antd'
import { api, type CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleAccess } from '../components/RoleAccess'
import { parseCsv } from '../utils/csv'
import { useCurrentPage } from '../utils/use-current-page'

type Period = { id: number; name: string; start_date: string; end_date: string; training: number; completion: number; exams: number; hours: number }
type Result = { employee_no: string; name: string; assigned: number; version: number; status: string;
  other_score: number | string | null; training_score: number | string | null; overall_score: number | string | null
  rates: { completion: number | string | null; exams: number | string | null; hours: number | string | null } }
type Entry = { employee_no: string; score: string; expected_version?: number }
const base = '/v1/performance/periods'
const statusText: Record<string, string> = { excluded: '当期无培训任务', zero_weight: '本期培训占比为零',
  needs_review: '请核对有考核依据的指标和权重', awaiting_other_score: '等待其他绩效分数', ready: '已计算' }
const fields = [['training', '培训占总绩效（%）'], ['completion', '完成率占培训得分（%）'],
  ['exams', '考试通过率占培训得分（%）'], ['hours', '学习时长达成率占培训得分（%）']] as const
const explain = (err: unknown) => err instanceof Error ? err.message : '暂时无法办理，请重试。'

export function parseScores(text: string): Entry[] {
  const sheet = parseCsv(text)
  if (sheet.error || sheet.empty || sheet.malformed.length || sheet.headers.join('|') !== '工号|其他绩效分数' || !sheet.rows.length)
    throw Error('请上传两列 CSV 表格，表头依次填写“工号”和“其他绩效分数”，每名员工一行。')
  const seen = new Set<string>()
  return sheet.rows.map(([number, mark], i) => {
    const employee_no = number.trim(), score = mark.trim()
    if (!employee_no || seen.has(employee_no) || !/^\d+(\.\d{1,2})?$/.test(score) || Number(score) > 100)
      throw Error(`请核对第 ${sheet.sourceLines[i]} 行。工号不可重复，分数须在 0 到 100 之间，最多两位小数。`)
    seen.add(employee_no)
    return { employee_no, score }
  })
}

export default function PerformancePage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} read="performance:read" permission="performance:score"><Periods /></RoleAccessProvider>
}

function Periods() {
  const current = useCurrentPage(), access = useRoleAccess()
  const [list, setList] = useState<Period[]>([]), [id, setId] = useState<number>()
  const [creating, setCreating] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const activeForm = useRef<{ pending: boolean } | null>(null)
  const saving = useRef(false)
  const [form] = Form.useForm<Omit<Period, 'id'>>()
  const period = list.find(p => p.id === id)
  useEffect(() => { let active = true
    api.get<Period[]>(base).then(rows => { if (active) { setList(rows); setId(rows[0]?.id) } })
      .catch(e => { if (active) setError(explain(e)) })
    return () => { active = false }
  }, [])
  const canCreate = () => current() && access.can('performance:configure')
  function openCreate() {
    if (!canCreate() || activeForm.current) return
    activeForm.current = { pending: false }
    setCreating(true)
  }
  function closeCreate() {
    activeForm.current = null
    setCreating(false)
  }
  async function create() {
    const attempt = activeForm.current
    if (!canCreate() || !attempt || attempt.pending || saving.current) return
    attempt.pending = true
    const values = await form.validateFields().catch(() => undefined)
    if (!values || !canCreate() || activeForm.current !== attempt || saving.current) {
      attempt.pending = false
      return
    }
    saving.current = true
    setBusy(true); setError('')
    try {
      const saved = await api.post<Period>(base, values)
      if (!current()) return
      setList(old => [saved, ...old])
      setId(saved.id)
      if (activeForm.current === attempt) {
        closeCreate()
        form.resetFields()
      }
    } catch (e) { if (current()) setError(explain(e)) }
    finally {
      attempt.pending = false
      saving.current = false
      if (current()) setBusy(false)
    }
  }
  return <Card title="绩效考核" extra={<RoleButton permission="performance:configure" onClick={openCreate}>新建考核期</RoleButton>}>
    {error && <Alert type="error" message={error} />}
    <Select aria-label="考核期" placeholder="选择考核期" style={{ minWidth: 260 }} value={id} onChange={setId}
      options={list.map(p => ({ value: p.id, label: p.name + ' · ' + p.start_date + ' 至 ' + p.end_date }))} />
    {period && <PeriodResults key={period.id} period={period} />}
    <RoleModal permission="performance:configure" title="新建考核期" open={creating}
      onCancel={closeCreate} onOk={() => void create()} confirmLoading={busy}>
      <Form form={form} layout="vertical">
        <Form.Item name="name" label="考核名称" rules={[{ required: true }]}><Input maxLength={100} /></Form.Item>
        <Space>{[['start_date', '开始日期'], ['end_date', '结束日期']].map(([name, label]) =>
          <Form.Item key={name} name={name} label={label} rules={[{ required: true }]}><Input type="date" /></Form.Item>)}</Space>
        {fields.map(([name, label]) => <Form.Item key={name} name={name} label={label} rules={[{ required: true }]}>
          <InputNumber min={0} max={100} precision={2} /></Form.Item>)}
      </Form>
    </RoleModal>
  </Card>
}

function PeriodResults({ period }: { period: Period }) {
  const current = useCurrentPage(), access = useRoleAccess()
  const [page, setPage] = useState(1), [search, setSearch] = useState(''), [refresh, setRefresh] = useState(0)
  const [data, setData] = useState<{ total: number; items: Result[] }>({ total: 0, items: [] })
  const [error, setError] = useState(''), [loading, setLoading] = useState(false), [busy, setBusy] = useState(false)
  const [person, setPerson] = useState<Result>(), [mark, setMark] = useState<number | null>(null)
  const [batch, setBatch] = useState<Entry[]>([]), [savedCount, setSavedCount] = useState(0)
  const fileInput = useRef<HTMLInputElement>(null)
  const selectedFile = useRef(0)
  const saving = useRef(false)
  useEffect(() => { let live = true
    setLoading(true); setError('')
    api.get<typeof data>(`${base}/${period.id}/results?page=${page}&q=${encodeURIComponent(search)}`)
      .then(value => { if (live) setData(value) }).catch(e => { if (live) { setData({total: 0, items: []}); setError(explain(e)) } })
      .finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [period.id, page, search, refresh])
  async function save(rows: Entry[]) {
    if (!current() || !rows.length || !access.can() || saving.current) return
    saving.current = true
    setBusy(true); setError(''); setSavedCount(0)
    try { const result = await api.post<{ saved: number }>(`${base}/${period.id}/scores`, { rows })
      if (current()) { setPerson(undefined); setBatch([]); setSavedCount(result.saved); setRefresh(r => r + 1) }
    } catch (e) { if (current()) setError(explain(e)) }
    finally {
      saving.current = false
      if (current()) setBusy(false)
    }
  }
  async function choose(file?: File) {
    if (!current() || !access.can() || saving.current) return
    const selection = ++selectedFile.current
    setBatch([]); setError(''); setSavedCount(0)
    if (!file) return
    try { const rows = parseScores(await file.text()); if (current() && selection === selectedFile.current) setBatch(rows) }
    catch (e) { if (current() && selection === selectedFile.current) setError(explain(e)) }
  }
  return <>
    <p>培训占总绩效 {period.training}%。其中，完成率占 {period.completion}%，考试通过率占 {period.exams}%，学习时长达成率占 {period.hours}%。</p>
    <p>本期没有培训任务时，直接采用其他绩效分数。任务无需考试时，考试权重按比例分给有依据的其他指标。</p>
    {error && <Alert type="error" message={error} />}
    {savedCount > 0 && <Alert type="success" message={`已保存 ${savedCount} 名员工的成绩。`} />}
    <Space wrap><Input.Search aria-label="查找员工" placeholder="输入姓名或工号" onSearch={q => { setSearch(q); setPage(1) }} allowClear />
      {access.can() && <>
        <input ref={fileInput} type="file" hidden accept=".csv,text/csv" onChange={e => { void choose(e.target.files?.[0]); e.target.value = '' }} />
        <RoleButton disabled={busy} onClick={() => fileInput.current?.click()}>导入其他绩效分数</RoleButton>
        <span>CSV 表头为“工号、其他绩效分数”。已有成绩可逐人更正。</span>
        {batch.length > 0 && <>
          <RoleButton loading={busy} onClick={() => void save(batch)}>确认导入 {batch.length} 人</RoleButton>
          <RoleButton disabled={busy} onClick={() => void choose()}>取消导入</RoleButton>
        </>}
      </>}
    </Space>
    <Table<Result> rowKey="employee_no" loading={loading} dataSource={data.items}
      pagination={{ current: page, pageSize: 25, total: data.total, showSizeChanger: false, onChange: setPage }}
      expandable={{ expandedRowRender: row => <p>本期分配 {row.assigned} 项任务。完成率 {row.rates.completion == null ? '无适用任务' : row.rates.completion + '%'}，
        考试通过率 {row.rates.exams == null ? '无考试要求' : row.rates.exams + '%'}，
        学习时长达成率 {row.rates.hours == null ? '无学时要求' : row.rates.hours + '%'}。</p> }}
      columns={[
        { title: '工号', dataIndex: 'employee_no' }, { title: '姓名', dataIndex: 'name' },
        ...[['其他绩效分数', 'other_score'], ['培训得分', 'training_score'], ['总绩效', 'overall_score']].map(([title, dataIndex]) =>
          ({ title, dataIndex, render: (v: number | string | null) => v ?? '—' })),
        { title: '考核情况', render: (_, row) => statusText[row.status] ?? '待核对' },
        ...(access.can() ? [{ title: '操作', render: (_: unknown, row: Result) => <RoleButton onClick={() => {
          setPerson(row); setMark(row.other_score == null ? null : Number(row.other_score))
        }}>{row.version ? '更正分数' : '登记分数'}</RoleButton> }] : []),
      ]} />
    <RoleModal title={person?.name + '的其他绩效分数'} open={!!person} confirmLoading={busy}
      okButtonProps={{ disabled: mark == null }} onCancel={() => setPerson(undefined)} onOk={() => {
        if (person && mark != null) void save([{ employee_no: person.employee_no, score: String(mark), expected_version: person.version }])
      }}>
      <InputNumber aria-label="其他绩效分数" value={mark} min={0} max={100} precision={2} onChange={setMark} />
    </RoleModal>
  </>
}
