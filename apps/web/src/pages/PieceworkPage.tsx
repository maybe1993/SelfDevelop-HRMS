import { useCurrentPage } from '../utils/use-current-page'
import { useCallback, useEffect, useRef, useState } from 'react'
import dayjs from 'dayjs'
import { Alert, App, Button, Card, DatePicker, Form, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import type { CurrentUser } from '../api/client'
import { pieceworkApi, pieceworkInputError, loadPieceworkLatest, type PieceworkEntry, type PieceworkLine, type PieceworkVersion } from '../api/piecework'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleAccess } from '../components/RoleAccess'
import { ErrorState, PageHeader } from '../components/States'
import { PieceworkLines } from '../components/PieceworkLines'
import { canAccess, canViewField } from '../utils/role-access'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { newRequestId } from '../utils/request-id'
import { pieceworkImport, PIECEWORK_HEADERS } from '../utils/piecework-import'

const READ = 'payroll:piecework_read', WRITE = 'payroll:piecework_write', REVIEW = 'payroll:piecework_review'
const statusLabels = { pending: '待审核', approved: '已通过', rejected: '已退回' }
function Status({ row }: { row: PieceworkVersion }) {
  return <Tag color={row.status === 'approved' ? 'green' : row.status === 'rejected' ? 'red' : 'gold'}>
    {statusLabels[row.status] ?? '待核对'}{row.is_latest ? '' : '（已有新提交）'}
  </Tag>
}
interface ManualValues { employee_id: number; reason: string; lines: PieceworkLine[] }

export default function PieceworkPage({ user }: { user?: CurrentUser | null }) {
  const read = [READ, WRITE, REVIEW].find(p => canAccess(user, p)) ?? READ
  return <RoleAccessProvider user={user} read={read} permission={WRITE}><PieceworkContent actorId={user?.user_id} amountsVisible={canViewField(user, 'payroll:view_amount', 'piecework')} /></RoleAccessProvider>
}

function PieceworkContent({ actorId, amountsVisible }: { actorId?: number; amountsVisible: boolean }) {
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
  const [manualOpen, setManualOpen] = useState(false), [importOpen, setImportOpen] = useState(false)
  const [editing, setEditing] = useState(false), [expected, setExpected] = useState<number | null | undefined>(undefined)
  const [baselineError, setBaselineError] = useState<unknown>(null), [submitError, setSubmitError] = useState<unknown>(null)
  const [requestId, setRequestId] = useState(''), [manualForm] = Form.useForm<ManualValues>()
  const [imported, setImported] = useState<PieceworkEntry[]>([]), [fileName, setFileName] = useState('')
  const [fileLoading, setFileLoading] = useState(false), [fileError, setFileError] = useState<unknown>(null), [importReason, setImportReason] = useState('')
  const [detailOpen, setDetailOpen] = useState(false), [detailLoading, setDetailLoading] = useState(false)
  const [detail, setDetail] = useState<PieceworkVersion | null>(null), [detailError, setDetailError] = useState<unknown>(null)
  const [reviewOpen, setReviewOpen] = useState(false), [reviewAction, setReviewAction] = useState<'approved' | 'rejected'>('approved')
  const [reviewReason, setReviewReason] = useState(''), [reviewError, setReviewError] = useState<unknown>(null)
  const [history, setHistory] = useState<{ sheet: number; page: number } | null>(null)
  const [historyRows, setHistoryRows] = useState<PieceworkVersion[]>([]), [historyTotal, setHistoryTotal] = useState(0), [historyError, setHistoryError] = useState<unknown>(null)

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
  function closeManual() { baselineSerial.current++; setManualOpen(false); setExpected(undefined); manualForm.resetFields() }
  function openManual(row?: PieceworkVersion) {
    if (!canWrite) return
    setEditing(!!row); setSubmitError(null); setBaselineError(null); setRequestId(newRequestId()); setExpected(row?.id)
    manualForm.resetFields(); manualForm.setFieldsValue({ employee_id: row?.employee_id, reason: '',
      lines: row?.lines?.map(({ project, quantity, unit, unit_price, source }) => ({ project, quantity, unit, unit_price, source }))
        ?? [{ project: '', unit: '件', quantity: '', unit_price: '', source: '' }] })
    setManualOpen(true)
  }
  async function saveManual() {
    if (!canWrite || expected === undefined) return
    let values: ManualValues
    try { values = await manualForm.validateFields() } catch { return }
    if (!isCurrentPage()) return
    setBusy(true); setSubmitError(null)
    try {
      const result = await pieceworkApi.submit({ request_id: requestId, period, source_type: 'manual', reason: values.reason,
        entries: [{ employee_id: values.employee_id, expected_version_id: expected, lines: values.lines }] })
      if (alive.current) { message.success(result.message); closeManual(); setPage(1); setReload(v => v+1) }
    } catch (e) { if (alive.current) setSubmitError(e) }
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
      const entries = pieceworkImport(text, people, latest)
      if (alive.current && serial === fileSerial.current) { setImported(entries); setFileName(file.name) }
    } catch (e) { if (alive.current && serial === fileSerial.current) setFileError(e) }
    finally { if (alive.current && serial === fileSerial.current) setFileLoading(false) }
  }
  async function saveImport() {
    if (!canWrite || !imported.length || !importReason.trim()) return
    setBusy(true); setSubmitError(null)
    try {
      const result = await pieceworkApi.submit({ request_id: requestId, period, source_type: 'import', reason: importReason.trim(), entries: imported })
      if (alive.current) { message.success(result.message); closeImport(); setPage(1); setReload(v => v+1) }
    } catch (e) { if (alive.current) setSubmitError(e) }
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
  return <Space direction="vertical" size={16} style={{ width: '100%' }}>
    <PageHeader title="计件工资资料" description="HR按员工和月份录入或导入，另一位有审核权限的薪资专员审核后才能用于工资试算。修改须重新审核，已锁定工资通过调整单处理。" />
    <Space wrap>
      <DatePicker aria-label="计件月份" picker="month" allowClear={false} value={dayjs(period+'-01')}
        disabled={busy || manualOpen || importOpen} onChange={d => { if (d) { setPeriod(d.format('YYYY-MM')); setPage(1); setDetailOpen(false); setHistory(null) } }} />
      <Button onClick={() => setReload(v => v+1)} disabled={busy}>刷新计件资料</Button>
      {canWrite && <RoleButton disabled={writeDisabled} onClick={() => openManual()}>录入计件资料</RoleButton>}
      {canWrite && <RoleButton disabled={writeDisabled} onClick={openImport}>导入计件CSV</RoleButton>}
      <RoleButton onClick={template}>下载计件模板</RoleButton>
    </Space>
    {!amountsVisible && <Alert type="info" showIcon message="当前账号可查看提交和审核状态，计件金额及填写明细以“***”显示。如需录入或审核，请联系管理员调整角色设置。" />}
    {peopleError && <Alert type="error" showIcon message="可管理人员名单未读完整，暂不能录入或导入。" action={<RoleButton onClick={() => void loadPeople()}>重读人员名单</RoleButton>} />}
    {canWrite && !peopleLoading && !peopleError && !people.length && <Alert type="info" message="当前没有可管理的员工，请先核对角色员工范围及员工档案。" />}
    {error ? <ErrorState error={error} onRetry={() => setReload(v => v+1)} /> : <Table rowKey="sheet_id" loading={loading} dataSource={rows}
      scroll={{ x: 780 }} pagination={{ current: page, pageSize: 100, total, showSizeChanger: false, onChange: setPage }} columns={[
        { title: '员工', render: (_, row) => `${row.employee_name}（${row.employee_no}）` },
        { title: '提交', render: (_, row) => `第${row.version}次` }, { title: '计件金额（元）', dataIndex: 'amount' },
        { title: '审核状态', render: (_, row) => <Status row={row} /> },
        { title: '操作', render: (_, row) => <Space><Button onClick={() => void showDetail(row.id)}>查看明细</Button>
          <Button onClick={() => setHistory({ sheet: row.sheet_id, page: 1 })}>历次提交</Button></Space> },
      ]} locale={{ emptyText: '本月还没有可查看的计件资料' }} />}
    <RoleModal forceRender open={manualOpen} title={editing ? '更正计件资料并重新提交' : '录入计件资料'} width={1040}
      okText="保存并提交审核" onOk={() => void saveManual()} confirmLoading={busy}
      okButtonProps={{ disabled: expected === undefined || !!baselineError || writeDisabled }} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} onCancel={closeManual}>
      {!!submitError && <ErrorState error={submitError} />}
      {!!baselineError && <ErrorState error={baselineError} onRetry={() => void readBaseline(manualForm.getFieldValue('employee_id'))} />}
      <Form form={manualForm} layout="vertical" onValuesChange={() => setRequestId(newRequestId())}>
        <Form.Item name="employee_id" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
          <Select disabled={editing || busy} showSearch optionFilterProp="label" options={people.map(p => ({ value: p.id, label: `${p.name}（${p.employee_no}）` }))}
            onChange={id => void readBaseline(id)} />
        </Form.Item>
        <Form.List name="lines">{(fields, { add, remove }) => <>
          {fields.map(({ key, name }) => <Card size="small" key={key} title={`第${name+1}条计件明细`} style={{ marginBottom: 8 }}
            extra={fields.length > 1 && <Button disabled={busy} onClick={() => remove(name)}>移除此条</Button>}>
            <Space wrap align="start">
              <Form.Item name={[name, 'project']} label="计件项目" rules={[{ required: true, whitespace: true, message: '请填写项目' }]}><Input maxLength={100} disabled={busy} /></Form.Item>
              <Form.Item name={[name, 'quantity']} label="数量" rules={[{ required: true, message: '请填写数量，没有产量填0' }, { pattern: /^\d+(?:\.\d{1,4})?$/, message: '数量须不小于0，最多4位小数' }]}><Input inputMode="decimal" disabled={busy} /></Form.Item>
              <Form.Item name={[name, 'unit']} label="单位" rules={[{ required: true, whitespace: true, message: '请填写单位' }]}><Input maxLength={20} disabled={busy} /></Form.Item>
              <Form.Item name={[name, 'unit_price']} label="单价（元）" rules={[{ required: true, message: '请填写单价' }, { pattern: /^\d+(?:\.\d{1,4})?$/, message: '单价须不小于0，最多4位小数' }]}><Input inputMode="decimal" disabled={busy} /></Form.Item>
            </Space>
            <Form.Item name={[name, 'source']} label="来源说明" rules={[{ required: true, whitespace: true, message: '请填写数量及单价依据' }]}><Input maxLength={500} disabled={busy} placeholder="如：本月产量记录编号、核对人及采用单价" /></Form.Item>
          </Card>)}
          <Button disabled={busy || fields.length >= 200} onClick={() => add({ unit: '件' })}>增加计件项目</Button>
        </>}</Form.List>
        <Form.Item name="reason" label="本次提交说明" rules={[{ required: true, whitespace: true, message: '请填写提交或更正原因' }]}><Input.TextArea maxLength={500} disabled={busy} /></Form.Item>
      </Form>
      <Alert type="info" showIcon message="数量和单价最多4位小数，金额由系统精确计算；没有产量请明确填0，不要留空。提交后仍需他人审核。" />
    </RoleModal>
    <RoleModal open={importOpen} title="导入计件CSV" width={1000} okText="整批提交审核" confirmLoading={busy}
      onOk={() => void saveImport()} okButtonProps={{ disabled: !imported.length || fileLoading || !importReason.trim() }}
      onCancel={closeImport} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" showIcon message={`所选月份：${period}。使用计件模板，每位员工可有多条项目；先核对整批，再提交他人审核。`} />
        <label>选择计件CSV文件<input aria-label="选择计件CSV文件" type="file" accept=".csv" disabled={busy || fileLoading}
          onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; void readFile(file) }} /></label>
        {fileLoading && <Typography.Text>正在读取文件并核对现有资料，请稍候…</Typography.Text>}
        {!!fileError && <ErrorState error={fileError} />}{!!submitError && <ErrorState error={submitError} />}
        {!!imported.length && <><Typography.Text>{fileName}：共{imported.length}位员工、{imported.reduce((n, e) => n+e.lines.length, 0)}条明细</Typography.Text>
          {imported.map(entry => <Card size="small" key={entry.employee_id} title={people.find(p => p.id === entry.employee_id)?.name ?? '待核对员工'}>
            <PieceworkLines lines={entry.lines} /></Card>)}</>}
        <label>整批提交说明<Input.TextArea aria-label="整批提交说明" value={importReason} maxLength={500} disabled={busy} onChange={e => { setImportReason(e.target.value); setRequestId(newRequestId()) }} /></label>
      </Space>
    </RoleModal>
    <Modal open={detailOpen} title="计件资料明细" width={1000} onCancel={() => { detailSerial.current++; setDetailOpen(false); setDetail(null) }} footer={<Button onClick={() => { detailSerial.current++; setDetailOpen(false); setDetail(null) }}>关闭</Button>}>
      {detailLoading && <Typography.Text>正在读取明细…</Typography.Text>}{!!detailError && <ErrorState error={detailError} />}
      {detail && <Space direction="vertical" style={{ width: '100%' }}>
        <Typography.Text>{detail.employee_name}（{detail.employee_no}），{detail.period}，第{detail.version}次提交，合计{detail.amount}元</Typography.Text>
        <Status row={detail} /><PieceworkLines lines={detail.lines ?? []} />
        <Typography.Text>提交说明：{detail.reason}</Typography.Text>
        {detail.review && <Typography.Text>审核说明：{detail.review.reason}</Typography.Text>}
        {detail.is_latest && <Space>{canWrite && <RoleButton onClick={() => { setDetailOpen(false); openManual(detail) }}>更正并重新提交</RoleButton>}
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
      {!!reviewError && <ErrorState error={reviewError} />}
      <label>审核说明<Input.TextArea aria-label="审核说明" value={reviewReason} maxLength={500} disabled={busy} onChange={e => setReviewReason(e.target.value)} /></label>
    </RoleModal>
    <Modal open={!!history} title="历次计件提交" width={800} onCancel={() => setHistory(null)} footer={<Button onClick={() => setHistory(null)}>关闭</Button>}>
      {historyError ? <ErrorState error={historyError} /> : <Table rowKey="id" dataSource={historyRows} pagination={{ current: history?.page ?? 1, total: historyTotal, pageSize: 20, showSizeChanger: false,
        onChange: p => setHistory(h => h ? { ...h, page: p } : null) }} columns={[
        { title: '提交', render: (_, row) => `第${row.version}次` }, { title: '金额（元）', dataIndex: 'amount' },
        { title: '状态', render: (_, row) => <Status row={row} /> },
        { title: '操作', render: (_, row) => <Button onClick={() => { setHistory(null); void showDetail(row.id) }}>查看这次明细</Button> },
      ]} />}
    </Modal>
  </Space>
}
