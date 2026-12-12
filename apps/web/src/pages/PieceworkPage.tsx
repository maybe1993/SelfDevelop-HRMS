import { useCurrentPage } from '../utils/use-current-page'
import { useCallback, useEffect, useRef, useState } from 'react'
import dayjs from 'dayjs'
import { Alert, App, Button, Card, DatePicker, Form, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { ApiError, type CurrentUser } from '../api/client'
import { pieceworkApi, pieceworkDepartments, pieceworkInputError, pieceworkWorkTerms, loadPieceworkLatest, PIECEWORK_DECIMAL, PIECEWORK_PRICE_MANAGE, PRICE_SCOPE_LABEL, type PieceworkEntry, type PieceworkLineInput, type PieceworkPriceQuote, type PieceworkVersion, type ProductionOptions } from '../api/piecework'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleAccess } from '../components/RoleAccess'
import { ErrorState, PageHeader } from '../components/States'
import { PieceworkProductionFields } from '../components/PieceworkProductionFields'
import PieceworkPricesPanel from '../components/PieceworkPricesPanel'
import { PieceworkLines } from '../components/PieceworkLines'
import { canAccess, canViewField } from '../utils/role-access'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { newRequestId } from '../utils/request-id'
import { pieceworkImport, quotePieceworkImport, quoteLine, pricedLinePayload, importedLinePayload, PIECEWORK_HEADERS, type QuotedCsvLine } from '../utils/piecework-import'

const READ = 'payroll:piecework_read', WRITE = 'payroll:piecework_write', REVIEW = 'payroll:piecework_review'
const statusLabels = { pending: '待审核', approved: '已通过', rejected: '已退回' }
function Status({ row }: { row: PieceworkVersion }) {
  return <Tag color={row.status === 'approved' ? 'green' : row.status === 'rejected' ? 'red' : 'gold'}>
    {statusLabels[row.status] ?? '待核对'}{row.is_latest ? '' : '（已有新提交）'}
  </Tag>
}
interface SubmissionError { error: unknown; title: string; fallbackMessage: string }
const quoteFailure = { title: '未能核对本期单价', fallbackMessage: '请核对每条明细后再试。' }
const checkSubmission = '请先查看计件资料，确认本次提交尚未完成后再试。'
const dividedTerms = '同一生产月有多段任职时，每段产量分别填写，没有产量的那一段填 0。请由有完整人员和部门权限的薪资专员整份提交。'

interface ManualValues { employee_id: number; reason: string; lines: PieceworkLineInput[] }
function quoteKey(employee?: number, lines?: PieceworkLineInput[]) {
  return JSON.stringify([employee, lines?.map(line => [
    line.project?.trim(), line.unit?.trim(), line.department_id, line.production_month, line.work_term,
  ])])
}

export default function PieceworkPage({ user }: { user?: CurrentUser | null }) {
  const read = [READ, WRITE, REVIEW].find(p => canAccess(user, p))
  const canManagePrices = canAccess(user, PIECEWORK_PRICE_MANAGE) && canViewField(user, 'payroll:view_amount', 'piecework')
  return <RoleAccessProvider user={user} read={read ?? (canManagePrices ? PIECEWORK_PRICE_MANAGE : READ)} permission={WRITE}>
    {read ? <PieceworkContent actorId={user?.user_id} amountsVisible={canViewField(user, 'payroll:view_amount', 'piecework')}
      canManagePrices={canManagePrices} /> : <PieceworkPricesPanel />}
  </RoleAccessProvider>
}

function PieceworkContent({ actorId, amountsVisible, canManagePrices }: {
  actorId?: number; amountsVisible: boolean; canManagePrices: boolean
}) {
  const isCurrentPage = useCurrentPage()
  const access = useRoleAccess(), canWrite = access.can(WRITE) && amountsVisible, canReview = access.can(REVIEW) && amountsVisible
  const { message } = App.useApp()
  const alive = useRef(true), nameSerial = useRef(0), detailSerial = useRef(0), baselineSerial = useRef(0), fileSerial = useRef(0)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; nameSerial.current++; detailSerial.current++; baselineSerial.current++; fileSerial.current++ }
  }, [])
  const [period, setPeriod] = useState(dayjs().format('YYYY-MM'))
  const [page, setPage] = useState(1), [reload, setReload] = useState(0)
  const [rows, setRows] = useState<PieceworkVersion[]>([]), [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [people, setPeople] = useState<StaffOption[]>([]), [peopleLoading, setPeopleLoading] = useState(false), [peopleError, setPeopleError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [pricesOpen, setPricesOpen] = useState(false)
  const [quoteBusy, setQuoteBusy] = useState(false)
  const [quotes, setQuotes] = useState<{ key: string; rows: PieceworkPriceQuote[] }>()
  const [manualOpen, setManualOpen] = useState(false), [importOpen, setImportOpen] = useState(false)
  const [editing, setEditing] = useState(false), [expected, setExpected] = useState<number | null | undefined>(undefined)
  const [baselineError, setBaselineError] = useState<unknown>(null), [submitError, setSubmitError] = useState<SubmissionError | null>(null)
  const [requestId, setRequestId] = useState(''), [manualForm] = Form.useForm<ManualValues>()
  const selectedEmployee = Form.useWatch('employee_id', manualForm)
  const selectedLines = Form.useWatch('lines', manualForm)
  const [production, setProduction] = useState<{ key: string; value?: ProductionOptions; error?: unknown }>()
  const [productionRetry, setProductionRetry] = useState(0)
  const productionKey = JSON.stringify([selectedEmployee, period, productionRetry])
  const currentProduction = production?.key === productionKey ? production : undefined
  const activeQuotes = quotes?.key === quoteKey(selectedEmployee, selectedLines) ? quotes?.rows : undefined
  const [imported, setImported] = useState<PieceworkEntry<QuotedCsvLine>[]>([]), [fileName, setFileName] = useState('')
  const [fileLoading, setFileLoading] = useState(false), [fileError, setFileError] = useState<unknown>(null), [importReason, setImportReason] = useState('')
  const [detailOpen, setDetailOpen] = useState(false), [detailLoading, setDetailLoading] = useState(false)
  const [detail, setDetail] = useState<PieceworkVersion | null>(null), [detailError, setDetailError] = useState<unknown>(null)
  const [reviewOpen, setReviewOpen] = useState(false), [reviewAction, setReviewAction] = useState<'approved' | 'rejected'>('approved')
  const [reviewReason, setReviewReason] = useState(''), [reviewError, setReviewError] = useState<unknown>(null)
  const [history, setHistory] = useState<{ sheet: number; page: number } | null>(null)
  const [historyRows, setHistoryRows] = useState<PieceworkVersion[]>([]), [historyTotal, setHistoryTotal] = useState(0), [historyError, setHistoryError] = useState<unknown>(null)

  useEffect(() => {
    if (!manualOpen || !selectedEmployee) { setProduction(undefined); return }
    let current = true
    void pieceworkApi.priceOptions(selectedEmployee, period).then(
      value => { if (current) setProduction({ key: productionKey, value }) },
      error => { if (current) setProduction({ key: productionKey, error }) },
    )
    return () => { current = false }
  }, [manualOpen, selectedEmployee, period, productionKey])

  useEffect(() => {
    let current = true
    setRows([]); setTotal(0); setError(null); setLoading(true)
    pieceworkApi.list(period, page).then(result => {
      if (current) { setRows(result.items); setTotal(result.total) }
    }, e => { if (current) setError(e) }).finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [period, page, reload])
  const loadPeople = useCallback(async () => {
    const serial = ++nameSerial.current
    setPeople([]); setPeopleLoading(true); setPeopleError(false)
    try { const values = await loadStaffOptions('piecework'); if (alive.current && serial === nameSerial.current) setPeople(values) }
    catch { if (alive.current && serial === nameSerial.current) setPeopleError(true) }
    finally { if (alive.current && serial === nameSerial.current) setPeopleLoading(false) }
  }, [])
  useEffect(() => { if (canWrite) void loadPeople() }, [canWrite, loadPeople])
  useEffect(() => {
    let current = true
    setHistoryRows([]); setHistoryTotal(0); setHistoryError(null)
    if (history) pieceworkApi.versions(history.sheet, history.page).then(r => {
      if (current) { setHistoryRows(r.items); setHistoryTotal(r.total) }
    }, e => { if (current) setHistoryError(e) })
    return () => { current = false }
  }, [history])

  async function readBaseline(id: number) {
    const serial = ++baselineSerial.current
    setExpected(undefined); setBaselineError(null)
    try {
      const data = await pieceworkApi.list(period, 1, id)
      if (!Number.isInteger(data.total) || data.total < 0 || data.total > 1 || !Array.isArray(data.items) || data.items.length !== data.total) throw pieceworkInputError('本月原计件资料未读完整，请重试。')
      if (alive.current && serial === baselineSerial.current) setExpected(data.items[0]?.id ?? null)
    } catch (e) { if (alive.current && serial === baselineSerial.current) setBaselineError(e) }
  }
  function closeManual() { baselineSerial.current++; setManualOpen(false); setExpected(undefined); setQuotes(undefined); manualForm.resetFields() }
  function openManual(row?: PieceworkVersion) {
    if (!canWrite) return
    setQuotes(undefined); setEditing(!!row); setSubmitError(null); setBaselineError(null); setRequestId(newRequestId()); setExpected(row?.id)
    manualForm.resetFields(); manualForm.setFieldsValue({ employee_id: row?.employee_id, reason: '',
      lines: row?.lines?.map(({ project, quantity, unit, source, department_id, production_month, work_term }) =>
        ({ project, quantity, unit, source, department_id, production_month, work_term }))
        ?? [{ project: '', unit: '件', quantity: '', source: '' }] })
    setManualOpen(true)
  }
  async function readQuotes() {
    if (!canWrite || quoteBusy) return
    const { employee_id, lines } = manualForm.getFieldsValue()
    setQuotes(undefined); setSubmitError(null)
    const base = currentProduction?.value
    const months = base?.production_months ?? []
    if (!employee_id || !base || !months.length || !lines?.length || lines.some(line =>
      !line.project?.trim() || !line.unit?.trim() ||
      (!line.production_month || !months.includes(line.production_month)))) {
      setSubmitError({
        error: pieceworkInputError('请先为每条明细填写计件项目和单位，并选择实际生产月份及工作部门。'),
        ...quoteFailure,
      })
      return
    }
    setQuoteBusy(true)
    try {
      const optionsByMonth = new Map<string, Promise<ProductionOptions>>()
      const rows = await Promise.all(lines.map(async (line, index) => {
        try {
          const month = line.production_month!
          let options = base
          if (months.length > 1) {
            let request = optionsByMonth.get(month)
            if (!request) { request = pieceworkApi.priceOptions(employee_id, period, month); optionsByMonth.set(month, request) }
            options = await request
          }
          const terms = pieceworkWorkTerms(options, month)
          const term = terms.find(t => t.start === line.work_term)
          if (terms.length && !term) throw pieceworkInputError('这个生产月有多段任职，请选择本条产量对应的工作日期。')
          if (!terms.length && line.work_term) throw pieceworkInputError('本月的工作日期选项已有变化，请重新选择生产月份。')
          const department = pieceworkDepartments(options, term).find(d => d.id === line.department_id)
          if (!department) throw pieceworkInputError('请选择本条产量对应的实际工作部门。')
          return await pieceworkApi.quote({ employee_id, period, project: line.project.trim(), unit: line.unit.trim(),
            department_id: department.id, production_month: month, work_term: term?.start })
        } catch (e) {
          if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 401) {
            throw pieceworkInputError(`第${index+1}条明细：${e.message}`)
          }
          throw e
        }
      }))
      if (isCurrentPage()) setQuotes({ key: quoteKey(employee_id, lines), rows })
    } catch (error) {
      if (isCurrentPage()) setSubmitError({ error, ...quoteFailure })
    } finally {
      if (isCurrentPage()) setQuoteBusy(false)
    }
  }
  async function saveManual() {
    if (!canWrite || expected === undefined) return
    let values: ManualValues
    try { values = await manualForm.validateFields() } catch { return }
    if (!isCurrentPage() || !quotes || quotes.key !== quoteKey(values.employee_id, values.lines) || quotes.rows.length !== values.lines.length) return
    setBusy(true); setSubmitError(null)
    try {
      const lines = values.lines.map((line, n) => pricedLinePayload(quoteLine(line, quotes.rows[n]!)))
      const result = await pieceworkApi.submit({ request_id: requestId, period, source_type: 'manual', reason: values.reason,
        entries: [{ employee_id: values.employee_id, expected_version_id: expected, lines }] })
      if (alive.current) { message.success(result.message); closeManual(); setPage(1); setReload(v => v+1) }
    } catch (error) {
      if (alive.current) setSubmitError({
        error, title: '提交计件资料时遇到问题', fallbackMessage: checkSubmission,
      })
    }
    finally { if (alive.current) setBusy(false) }
  }
  function openImport() {
    if (!canWrite) return
    fileSerial.current++; setImported([]); setFileName(''); setFileError(null); setSubmitError(null); setImportReason(''); setRequestId(newRequestId()); setImportOpen(true)
  }
  function closeImport() { fileSerial.current++; setImportOpen(false); setImported([]); setFileName(''); setFileLoading(false) }
  async function readFile(file?: File) {
    const serial = ++fileSerial.current
    setImported([]); setFileName(''); setFileError(null); setRequestId(newRequestId())
    if (!file) return
    setFileLoading(true)
    try {
      if (!file.name.toLowerCase().endsWith('.csv') || file.size > 5*1024*1024) throw pieceworkInputError('请选择不超过5MB的CSV文件，可在Excel中另存为UTF-8 CSV。')
      const text = await file.text()
      if (!alive.current || serial !== fileSerial.current) return
      const latest = await loadPieceworkLatest(period)
      if (!alive.current || serial !== fileSerial.current) return
      const entries = await quotePieceworkImport(pieceworkImport(text, people, latest), period,
        () => alive.current && serial === fileSerial.current)
      if (alive.current && serial === fileSerial.current) { setImported(entries); setFileName(file.name) }
    } catch (e) { if (alive.current && serial === fileSerial.current) setFileError(e) }
    finally { if (alive.current && serial === fileSerial.current) setFileLoading(false) }
  }
  async function saveImport() {
    if (!canWrite || !imported.length || !importReason.trim()) return
    setBusy(true); setSubmitError(null)
    try {
      const result = await pieceworkApi.submit({ request_id: requestId, period, source_type: 'import', reason: importReason.trim(),
        entries: imported.map(entry => ({ ...entry, lines: entry.lines.map(importedLinePayload) })) })
      if (alive.current) { message.success(result.message); closeImport(); setPage(1); setReload(v => v+1) }
    } catch (error) {
      if (alive.current) setSubmitError({
        error, title: '整批提交计件资料时遇到问题', fallbackMessage: checkSubmission,
      })
    }
    finally { if (alive.current) setBusy(false) }
  }
  async function showDetail(id: number) {
    const serial = ++detailSerial.current
    setDetail(null); setDetailError(null); setDetailOpen(true); setDetailLoading(true)
    try { const value = await pieceworkApi.detail(id); if (alive.current && serial === detailSerial.current) setDetail(value) }
    catch (e) { if (alive.current && serial === detailSerial.current) setDetailError(e) }
    finally { if (alive.current && serial === detailSerial.current) setDetailLoading(false) }
  }
  async function review() {
    if (!canReview || !detail || detail.created_by === actorId || !reviewReason.trim()) return
    setBusy(true); setReviewError(null)
    try {
      const result = await pieceworkApi.review(detail.id, reviewAction, reviewReason.trim())
      if (alive.current) { message.success(result.message); setReviewOpen(false); setReload(v => v+1); void showDetail(detail.id) }
    } catch (e) { if (alive.current) setReviewError(e) }
    finally { if (alive.current) setBusy(false) }
  }
  function template() {
    const url = URL.createObjectURL(new Blob(['\ufeff'+PIECEWORK_HEADERS.join(',')+'\r\n'], { type: 'text/csv;charset=utf-8' }))
    const a = document.createElement('a'); a.href = url; a.download = '计件资料模板.csv'; a.click(); URL.revokeObjectURL(url)
  }
  const writeDisabled = peopleLoading || peopleError || people.length === 0 || busy
  const detailAmountsVisible = amountsVisible && !detail?.amounts_hidden
  const visibleAmount = (row: PieceworkVersion) => amountsVisible && !row.amounts_hidden ? row.amount : '***'
  return <Space direction="vertical" size={16} style={{ width: '100%' }}>
    <PageHeader title="计件工资资料" description="按员工、实际生产月份和工作部门录入产量。迟到的产量归原工资期，原工资已锁定时通过工资调整处理。计件资料须经另一位有审核权限的薪资专员审核。" />
    <Space wrap>
      <DatePicker aria-label="计件月份" picker="month" allowClear={false} value={dayjs(period+'-01')}
        disabled={busy || manualOpen || importOpen} onChange={d => { if (d) { setPeriod(d.format('YYYY-MM')); setPage(1); setDetailOpen(false); setHistory(null) } }} />
      <Button onClick={() => setReload(v => v+1)} disabled={busy}>刷新计件资料</Button>
      {canWrite && <RoleButton disabled={writeDisabled} onClick={() => openManual()}>录入计件资料</RoleButton>}
      {canWrite && <RoleButton disabled={writeDisabled} onClick={openImport}>导入计件CSV</RoleButton>}
      <RoleButton onClick={template}>下载计件模板</RoleButton>
      {canManagePrices && <RoleButton permission={PIECEWORK_PRICE_MANAGE} onClick={() => setPricesOpen(true)}>设置计件单价</RoleButton>}
    </Space>
    {!amountsVisible && <Alert type="info" showIcon message="当前账号可查看提交和审核状态，计件金额及填写明细以“***”显示。如需录入或审核，请联系管理员调整角色设置。" />}
    {peopleError && <Alert type="error" showIcon message="可管理人员名单未读完整，暂不能录入或导入。" action={<RoleButton onClick={() => void loadPeople()}>重读人员名单</RoleButton>} />}
    {canWrite && !peopleLoading && !peopleError && !people.length && <Alert type="info" message="当前没有可管理的员工，请先核对角色员工范围及员工档案。" />}
    {error ? <ErrorState error={error} onRetry={() => setReload(v => v+1)} /> : <Table rowKey="sheet_id" loading={loading} dataSource={rows}
      scroll={{ x: 780 }} pagination={{ current: page, pageSize: 100, total, showSizeChanger: false, onChange: setPage }} columns={[
        { title: '员工', render: (_, row) => `${row.employee_name}（${row.employee_no}）` },
        { title: '提交', render: (_, row) => `第${row.version}次` }, { title: '计件金额（元）', render: (_, row) => visibleAmount(row) },
        { title: '审核状态', render: (_, row) => <Status row={row} /> },
        { title: '操作', render: (_, row) => <Space><Button onClick={() => void showDetail(row.id)}>查看明细</Button>
          <Button onClick={() => setHistory({ sheet: row.sheet_id, page: 1 })}>历次提交</Button></Space> },
      ]} locale={{ emptyText: '本月还没有可查看的计件资料' }} />}
    {canManagePrices && pricesOpen && <Modal open title="计件单价设置" width={1050} footer={null} onCancel={() => setPricesOpen(false)}>
      <PieceworkPricesPanel />
    </Modal>}
    <RoleModal forceRender open={manualOpen} title={editing ? '更正计件资料并重新提交' : '录入计件资料'} width={1040}
      okText="保存并提交审核" onOk={() => void saveManual()} confirmLoading={busy}
      okButtonProps={{ disabled: expected === undefined || !!baselineError || writeDisabled || !activeQuotes || quoteBusy }}
      cancelButtonProps={{ disabled: busy || quoteBusy }} closable={!busy && !quoteBusy} maskClosable={!busy && !quoteBusy} onCancel={closeManual}>
      {!!submitError && <ErrorState {...submitError} />}
      {!!baselineError && <ErrorState error={baselineError} onRetry={() => void readBaseline(manualForm.getFieldValue('employee_id'))} />}
      {!!currentProduction?.error && <ErrorState error={currentProduction.error} onRetry={() => setProductionRetry(n => n+1)} />}
      {currentProduction?.value && !currentProduction.value.production_months.length && <Alert type="info"
        message="本工资期没有可核对的实际工作日期和部门，请核对产量所属工资期及员工工作记录。" />}
      <Form form={manualForm} layout="vertical" disabled={busy || quoteBusy} onValuesChange={(_, values) => {
        setRequestId(newRequestId())
        if (quotes && quotes.key !== quoteKey(values.employee_id, values.lines)) setQuotes(undefined)
      }}>
        <Form.Item name="employee_id" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
          <Select disabled={editing || busy} showSearch optionFilterProp="label" options={people.map(p => ({ value: p.id, label: `${p.name}（${p.employee_no}）` }))}
            onChange={id => {
              const lines = manualForm.getFieldValue('lines') as PieceworkLineInput[]
              manualForm.setFieldValue('lines', lines.map(line => ({ ...line, department_id: undefined, production_month: undefined, work_term: undefined })))
              void readBaseline(id)
            }} />
        </Form.Item>
        <Form.List name="lines">{(fields, { add, remove }) => <>
          {fields.map(({ key, name }) => <Card size="small" key={key} title={`第${name+1}条计件明细`} style={{ marginBottom: 8 }}
            extra={fields.length > 1 && <Button disabled={busy || quoteBusy} onClick={() => remove(name)}>移除此条</Button>}>
            <Space wrap align="start">
              <Form.Item name={[name, 'project']} label="计件项目" rules={[{ required: true, whitespace: true, message: '请填写项目' }]}><Input maxLength={100} disabled={busy} /></Form.Item>
              <Form.Item name={[name, 'quantity']} label="数量" rules={[{ required: true, message: '请填写数量，没有产量填0' }, { pattern: PIECEWORK_DECIMAL, message: '数量须不小于0，最多4位小数' }]}><Input inputMode="decimal" disabled={busy} /></Form.Item>
              <Form.Item name={[name, 'unit']} label="单位" rules={[{ required: true, whitespace: true, message: '请填写单位' }]}><Input maxLength={20} disabled={busy} /></Form.Item>
            </Space>
            <PieceworkProductionFields form={manualForm} name={name} employee={selectedEmployee} period={period}
              base={currentProduction?.value} active={manualOpen} disabled={busy || quoteBusy} />
            {activeQuotes?.[name] && <Typography.Paragraph>
              适用单价 {activeQuotes[name].unit_price} 元（{PRICE_SCOPE_LABEL[activeQuotes[name].scope]}，{activeQuotes[name].effective_period} 起生效）
            </Typography.Paragraph>}
            <Form.Item name={[name, 'source']} label="来源说明" rules={[{ required: true, whitespace: true, message: '请填写数量来源' }]}><Input maxLength={500} disabled={busy} placeholder="如：产量记录编号及数量核对人" /></Form.Item>
          </Card>)}
          <Button disabled={busy || quoteBusy || fields.length >= 200} onClick={() => add({ unit: '件' })}>增加计件项目</Button>
        </>}</Form.List>
        <Form.Item name="reason" label="本次提交说明" rules={[{ required: true, whitespace: true, message: '请填写提交或更正原因' }]}><Input.TextArea maxLength={500} disabled={busy} /></Form.Item>
      </Form>
      <Space direction="vertical">
        <Button disabled={!selectedEmployee || busy} loading={quoteBusy} onClick={() => void readQuotes()}>核对本期单价</Button>
        <Alert type="info" showIcon message="系统按个人、实际工作部门、公司的顺序查价。调动或借调期间按实际工作部门分别填产量；没有产量可填 0。" />
        {!!currentProduction?.value?.work_terms?.length && <Alert type="info" showIcon message={dividedTerms}
          description={editing ? '请依据原始产量记录分段填写。原提交会保留，更正后的资料须重新审核。' : undefined} />}
      </Space>
    </RoleModal>
    <RoleModal open={importOpen} title="导入计件CSV" width={1000} okText="整批提交审核" confirmLoading={busy}
      onOk={() => void saveImport()} okButtonProps={{ disabled: !imported.length || fileLoading || !importReason.trim() }}
      onCancel={closeImport} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" showIcon message={`所选月份：${period}。请按原工资期导入。实际工作部门和生产月份只有一个可用选项时可留空；有多个选项时须填写。旧模板单价会与系统核对。`} />
        <Typography.Text>{dividedTerms} 多段任职的生产月须逐行填写“本段工作开始日”，格式为 YYYY-MM-DD，可在录入页面查看日期。</Typography.Text>
        <label>选择计件CSV文件<input aria-label="选择计件CSV文件" type="file" accept=".csv" disabled={busy || fileLoading}
          onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; void readFile(file) }} /></label>
        {fileLoading && <Typography.Text>正在读取文件并核对实际工作部门和单价，请稍候…</Typography.Text>}
        {!!fileError && <ErrorState error={fileError} title="未能读取计件文件"
          fallbackMessage="请核对文件内容，重新选择文件后再试。" />}
        {!!submitError && <ErrorState {...submitError} />}
        {submitError?.error instanceof ApiError && submitError.error.status === 409 && <Typography.Text>
          如提示生产月份、实际工作部门或本段工作开始日不明确，请补齐 CSV 对应列后重新导入。
        </Typography.Text>}
        {!!imported.length && <><Typography.Text>{fileName}：共{imported.length}位员工、{imported.reduce((n, e) => n+e.lines.length, 0)}条明细</Typography.Text>
          {imported.map(entry => <Card size="small" key={entry.employee_id} title={people.find(p => p.id === entry.employee_id)?.name ?? '待核对员工'}>
            <PieceworkLines lines={entry.lines} /></Card>)}</>}
        <label>整批提交说明<Input.TextArea aria-label="整批提交说明" value={importReason} maxLength={500} disabled={busy} onChange={e => { setImportReason(e.target.value); setRequestId(newRequestId()) }} /></label>
      </Space>
    </RoleModal>
    <Modal open={detailOpen} title="计件资料明细" width={1000} onCancel={() => { detailSerial.current++; setDetailOpen(false); setDetail(null) }} footer={<Button onClick={() => { detailSerial.current++; setDetailOpen(false); setDetail(null) }}>关闭</Button>}>
      {detailLoading && <Typography.Text>正在读取明细…</Typography.Text>}{!!detailError && <ErrorState error={detailError} />}
      {detail && <Space direction="vertical" style={{ width: '100%' }}>
        <Typography.Text>{detail.employee_name}（{detail.employee_no}），{detail.period}，第{detail.version}次提交，合计{visibleAmount(detail)}元</Typography.Text>
        <Status row={detail} />{detailAmountsVisible && <PieceworkLines lines={detail.lines ?? []} />}
        <Typography.Text>提交说明：{detailAmountsVisible ? detail.reason : '***'}</Typography.Text>
        {detail.review && <Typography.Text>审核说明：{detailAmountsVisible ? detail.review.reason : '***'}</Typography.Text>}
        {detail.is_latest && detailAmountsVisible && <Space>{canWrite && <RoleButton onClick={() => { setDetailOpen(false); openManual(detail) }}>更正并重新提交</RoleButton>}
          {canReview && detail.status === 'pending' && typeof actorId === 'number' && detail.created_by !== actorId && <>
            <RoleButton permission={REVIEW} onClick={() => { setReviewAction('approved'); setReviewReason(''); setReviewError(null); setReviewOpen(true) }}>通过审核</RoleButton>
            <RoleButton permission={REVIEW} danger onClick={() => { setReviewAction('rejected'); setReviewReason(''); setReviewError(null); setReviewOpen(true) }}>退回更正</RoleButton>
          </>}</Space>}
      </Space>}
    </Modal>
    <RoleModal permission={REVIEW} open={reviewOpen} title={reviewAction === 'approved' ? '确认通过计件审核' : '退回计件资料'}
      okText={reviewAction === 'approved' ? '确认通过' : '确认退回'} onOk={() => void review()} onCancel={() => setReviewOpen(false)}
      confirmLoading={busy} okButtonProps={{ disabled: !reviewReason.trim() }} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy}>
      <Alert type="info" message={`请核对${detail?.employee_name ?? '员工'}的${detail?.period ?? ''}计件明细及合计${detail?.amount ?? ''}元。审核通过后可用于工资试算。`} />
      {!!reviewError && <ErrorState error={reviewError}
        title={reviewAction === 'approved' ? '通过计件审核时遇到问题' : '退回计件资料时遇到问题'}
        fallbackMessage="请先查看计件资料的审核状态，确认仍待审核后再试。" />}
      <label>审核说明<Input.TextArea aria-label="审核说明" value={reviewReason} maxLength={500} disabled={busy} onChange={e => setReviewReason(e.target.value)} /></label>
    </RoleModal>
    <Modal open={!!history} title="历次计件提交" width={800} onCancel={() => setHistory(null)} footer={<Button onClick={() => setHistory(null)}>关闭</Button>}>
      {historyError ? <ErrorState error={historyError} /> : <Table rowKey="id" dataSource={historyRows} pagination={{ current: history?.page ?? 1, total: historyTotal, pageSize: 20, showSizeChanger: false,
        onChange: p => setHistory(h => h ? { ...h, page: p } : null) }} columns={[
        { title: '提交', render: (_, row) => `第${row.version}次` }, { title: '金额（元）', render: (_, row) => visibleAmount(row) },
        { title: '状态', render: (_, row) => <Status row={row} /> },
        { title: '操作', render: (_, row) => <Button onClick={() => { setHistory(null); void showDetail(row.id) }}>查看这次明细</Button> },
      ]} />}
    </Modal>
  </Space>
}
