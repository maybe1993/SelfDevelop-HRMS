import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Input, InputNumber, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { CurrentUser } from '../api/client'
import { ApiError } from '../api/client'
import { documentError, documentId, downloadDocument, listDocuments, readDocument, readDocumentRows,
  registerDocument, DOCUMENT_BYTES, type DocumentList, type DocumentReceipt, type DocumentRows } from '../api/payroll-source-documents'
import { RoleAccessProvider, useRoleAccess } from '../components/RoleAccess'
import { ErrorState, ForbiddenState, PageHeader } from '../components/States'
import { newRequestId } from '../utils/request-id'
import { canAccess } from '../utils/role-access'
import { useCurrentPage } from '../utils/use-current-page'

const REGISTER = 'payroll:document_register', READ = 'payroll:document_read'
function Receipt({ value }: { value: DocumentReceipt }) {
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Tag>{value.status === 'SCOPE_IDENTIFIED' ? '人员和字段已识别' : '仍待核对'}</Tag>
    <Alert type="info" showIcon message={value.message} />
    <label>保管编号<Input aria-label="当前原件保管编号" readOnly value={value.document_id} /></label>
  </Space>
}
export default function PayrollSourceDocumentsPage({ user }: { user?: CurrentUser | null }) {
  if (!canAccess(user, REGISTER) && !canAccess(user, READ)) return <ForbiddenState permission={READ} />
  return <RoleAccessProvider user={user} read={canAccess(user, READ) ? READ : REGISTER} permission={REGISTER}
    writeField={{ code: 'payroll:view_amount', context: 'payroll' }}><Content /></RoleAccessProvider>
}
function Content() {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const canRead = visible && access.can(READ), canRegister = visible && access.can(REGISTER)
  const rights = useRef({ canRead, canRegister }); rights.current = { canRead, canRegister }
  const [file, setFile] = useState<File>(), [registering, setRegistering] = useState(false), [uncertain, setUncertain] = useState(false)
  const [registration, setRegistration] = useState<DocumentReceipt>(), [uploadError, setUploadError] = useState<unknown>(null)
  const input = useRef<HTMLInputElement>(null), key = useRef(''), uploadSerial = useRef(0)
  const [page, setPage] = useState(1), [reload, setReload] = useState(0), [listing, setListing] = useState<DocumentList>()
  const [listBusy, setListBusy] = useState(false), [listError, setListError] = useState<unknown>(null), listSerial = useRef(0)
  const [lookup, setLookup] = useState(''), [selected, setSelected] = useState<DocumentReceipt>(), [statusBusy, setStatusBusy] = useState(false)
  const [contentError, setContentError] = useState<unknown>(null), selectionSerial = useRef(0)
  const [sheet, setSheet] = useState(1), [start, setStart] = useState(1), [end, setEnd] = useState(10)
  const [rows, setRows] = useState<DocumentRows>(), [reading, setReading] = useState(false), [downloading, setDownloading] = useState(false)
  const urls = useRef(new Set<string>()), timers = useRef(new Set<number>())
  useEffect(() => () => { uploadSerial.current++; selectionSerial.current++; timers.current.forEach(timer => window.clearTimeout(timer)); timers.current.clear(); urls.current.forEach(url => URL.revokeObjectURL(url)); urls.current.clear() }, [])
  useEffect(() => {
    const request = ++listSerial.current
    setListing(undefined); setListError(null); setListBusy(canRead)
    if (canRead) listDocuments(page).then(value => { if (alive() && request === listSerial.current) setListing(value) }, error => { if (alive() && request === listSerial.current) setListError(error) })
      .finally(() => { if (alive() && request === listSerial.current) setListBusy(false) })
    return () => { listSerial.current++ }
  }, [page, reload, canRead, alive])
  function choose(next?: File) {
    if (!rights.current.canRegister || registering || uncertain) return
    uploadSerial.current++; setFile(undefined); setRegistration(undefined); setUploadError(null); key.current = ''
    if (!next) return
    if (!next.size || next.size >= DOCUMENT_BYTES || !/\.(csv|xlsx|xls)$/i.test(next.name)) {
      setUploadError(documentError('请选择有内容且小于20MB的CSV或Excel（xlsx、xls）原工资文件。', 'PAYROLL_DOCUMENT_FILE_INVALID')); return
    }
    setFile(next); key.current = newRequestId()
  }
  async function upload() {
    if (!rights.current.canRegister || !file || !key.current || registering) return
    const request = uploadSerial.current
    setRegistering(true); setUploadError(null)
    try {
      const value = await registerDocument(file, key.current)
      if (!alive() || request !== uploadSerial.current || !rights.current.canRegister) return
      setRegistration(value); setFile(undefined); key.current = ''; setUncertain(false)
      if (input.current) input.current.value = ''
      if (rights.current.canRead) { setPage(1); setReload(n => n + 1) }
      message.success(value.idempotent ? '已回读本次保管凭据，没有重复登记。' : '原件已保管，尚未核定或计入工资。')
    } catch (error) {
      if (!alive() || request !== uploadSerial.current) return
      setUploadError(error)
      setUncertain(error instanceof ApiError && (error.status === 0 || error.status >= 500 || error.code === 'PAYROLL_DOCUMENT_RESPONSE_INCOMPLETE'))
    } finally { if (alive()) setRegistering(false) }
  }
  async function status(id: string) {
    if (!rights.current.canRead) return
    const request = ++selectionSerial.current
    setLookup(id.trim())
    setRows(undefined); setSelected(undefined); setContentError(null); setStatusBusy(true); setReading(false); setDownloading(false)
    try {
      const value = await readDocument(id.trim())
      if (alive() && request === selectionSerial.current && rights.current.canRead) { setSelected(value); setLookup(value.document_id) }
    } catch (error) { if (alive() && request === selectionSerial.current) setContentError(error) }
    finally { if (alive() && request === selectionSerial.current) setStatusBusy(false) }
  }
  function contentFailed(error: unknown, request: number) {
    if (!alive() || request !== selectionSerial.current) return
    setRows(undefined); setContentError(error)
    setSelected(value => value ? { ...value, rows_available: false, original_available: false } : value)
  }
  async function preview() {
    const id = lookup.trim()
    if (!rights.current.canRead || !documentId(id) || reading || downloading) return
    const request = ++selectionSerial.current
    setStatusBusy(false); setRows(undefined); setContentError(null); setReading(true)
    if (selected?.document_id.toLowerCase() !== id.toLowerCase()) setSelected(undefined)
    try {
      const value = await readDocumentRows(id, sheet - 1, start, end)
      if (alive() && request === selectionSerial.current && rights.current.canRead) setRows(value)
    } catch (error) { contentFailed(error, request) }
    finally { if (alive() && request === selectionSerial.current) setReading(false) }
  }
  async function download() {
    if (!rights.current.canRead || !selected?.original_available || reading || downloading) return
    const request = selectionSerial.current
    setContentError(null); setDownloading(true)
    try {
      const result = await downloadDocument(selected.document_id)
      if (!alive() || request !== selectionSerial.current || !rights.current.canRead) return
      const url = URL.createObjectURL(result.blob); urls.current.add(url)
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = result.filename; anchor.hidden = true
      document.body.appendChild(anchor); anchor.click(); anchor.remove()
      const timer = window.setTimeout(() => { URL.revokeObjectURL(url); urls.current.delete(url); timers.current.delete(timer) }, 2500)
      timers.current.add(timer)
    } catch (error) { contentFailed(error, request) }
    finally { if (alive() && request === selectionSerial.current) setDownloading(false) }
  }
  if (!visible) return <div style={{ padding: 24 }}><PageHeader title="工资原件" /><Alert type="info" showIcon message="当前账号不能完整查看工资金额，暂不能登记或查阅工资原件。请联系管理员核对显示设置。" /></div>
  const busy = statusBusy || reading || downloading
  const columns: ColumnsType<DocumentRows['rows'][number]> = [
    { title: '原行号', dataIndex: 'row', width: 80 },
    { title: '显示情况', render: (_, row) => row.complete ? '本行已全部显示' : '本行仅显示获准内容' },
    { title: '原坐标与原值', render: (_, row) => row.cells.length ? <Space direction="vertical">{row.cells.map(cell =>
      <span key={cell.coordinate} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}><strong>{cell.coordinate}</strong>：<span>{String(cell.value)}</span></span>)}</Space>
      : '本行未提供可显示内容，不表示原件为空' },
  ]
  return <div style={{ padding: 24 }}>
    <PageHeader title="工资原件保管与查阅" description="登记和查阅分开授权。原件保管不等于工资已核定，也不会修改或发放工资。" />
    {canRegister && <Card title="登记原工资文件" style={{ marginBottom: 16 }}>
      <p>支持CSV和Excel（xlsx、xls），文件需小于20MB。页面不在提交前解析或展示文件内容。</p>
      <input ref={input} type="file" aria-label="选择工资原件" accept=".csv,.xlsx,.xls" hidden onChange={event => choose(event.target.files?.[0])} />
      <Space wrap><Button disabled={registering || uncertain} onClick={() => { if (input.current) { input.current.value = ''; input.current.click() } }}>选择原件</Button>
        <Button type="primary" disabled={!file || registering} loading={registering} onClick={() => void upload()}>{uncertain ? '重试本次登记' : '登记并保管'}</Button>
        {file && <span>已选择一份文件，等待登记。</span>}</Space>
      {uncertain && <Alert type="warning" showIcon style={{ marginTop: 12 }} message="暂时无法确认登记结果" description="请重试本次登记以回读原凭据；系统保留同一个编号，不另建一份。" />}
      {uploadError != null && <Alert type="warning" showIcon style={{ marginTop: 12 }} message={uploadError instanceof ApiError ? uploadError.message : '暂时未能完成登记，请稍后重试。'} />}
      {registration && <div style={{ marginTop: 16 }}><Receipt value={registration} />{!canRead && <p>本账号可登记保管；查阅内容还需另行开通查看权限。</p>}</div>}
    </Card>}
    {canRead && <>
      <Card title="我登记的原件" style={{ marginBottom: 16 }}>
        <Button disabled={listBusy} onClick={() => setReload(n => n + 1)}>重新读取凭据</Button>
        {listError != null ? <ErrorState error={listError} onRetry={() => setReload(n => n + 1)} /> : <Table rowKey="document_id" loading={listBusy} dataSource={listing?.items ?? []} pagination={false}
          locale={{ emptyText: listing?.next_page ? '本页没有当前可查看的凭据，可继续翻页或按编号查阅' : '还没有当前可查看的登记凭据' }} columns={[
            { title: '保管编号', render: (_, value) => value.document_id.slice(0, 8) },
            { title: '保管状态', render: (_, value) => value.status === 'SCOPE_IDENTIFIED' ? '人员和字段已识别' : '仍待核对' },
            { title: '操作', render: (_, value) => <Button type="link" onClick={() => void status(value.document_id)}>查看凭据</Button> },
          ]} />}
        <Space><Button disabled={page <= 1 || listBusy} onClick={() => setPage(n => n - 1)}>上一页</Button><span>第{page}页</span>
          <Button disabled={!listing?.next_page || listBusy} onClick={() => setPage(listing?.next_page ?? page)}>下一页</Button></Space>
      </Card>
      <Card title="按保管编号查阅">
        <Space wrap><Input aria-label="原件保管编号" value={lookup} placeholder="粘贴完整保管编号" style={{ width: 340 }} onChange={event => {
          selectionSerial.current++; setLookup(event.target.value); setSelected(undefined); setRows(undefined); setContentError(null); setStatusBusy(false); setReading(false); setDownloading(false)
        }} />
          <Button disabled={statusBusy || !documentId(lookup.trim())} onClick={() => void status(lookup)}>读取保管凭据</Button></Space>
        <p>可按明确的保管编号申请查阅所选行，服务器逐行核对人员和显示权限。整件状态不代表每一行都不可查。</p>
        <Space wrap>
          <label>第几张表<InputNumber aria-label="第几张表" min={1} max={256} precision={0} value={sheet} disabled={busy} onChange={value => { if (value !== null) setSheet(value) }} /></label>
          <label>起始行<InputNumber aria-label="起始行" min={1} precision={0} value={start} disabled={busy} onChange={value => { if (value !== null) setStart(value) }} /></label>
          <label>结束行<InputNumber aria-label="结束行" min={1} precision={0} value={end} disabled={busy} onChange={value => { if (value !== null) setEnd(value) }} /></label>
          <Button loading={reading} disabled={busy || !documentId(lookup.trim())} onClick={() => void preview()}>查阅所选行</Button><span>CSV填第1张表，一次最多500行。</span>
        </Space>
        {statusBusy && <p role="status">正在核对保管凭据，请稍候…</p>}
        {contentError != null && <ErrorState error={contentError} />}
        {selected && <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
          <Receipt value={selected} />
          <Button disabled={busy} onClick={() => void status(selected.document_id)}>重新核对查阅条件</Button>
          {!selected.rows_available && <Alert type="info" showIcon message="目前未确认有可查阅内容，仍可按具体行号申请，由服务器核对本次范围。" />}
          {selected.original_available ? <Button loading={downloading} disabled={busy} onClick={() => void download()}>下载整份原件</Button>
            : <Alert type="info" showIcon message="当前不能下载整份原件。可读行不代表整件可下载，请先核对附加内容和角色设置。" />}
        </Space>}
        {rows && <Card size="small" title={`第${rows.sheet_index + 1}张表，第${rows.start_row}至${rows.end_row}行`} style={{ width: '100%', marginTop: 16 }}>
          <p>本次保管编号：{rows.document_id}</p>
          <Alert type={rows.partial ? 'warning' : 'info'} showIcon message={rows.message}
            description="按实际坐标显示本次有权查阅的原值；未显示的行或格不能当作空白或0，也不能据此改工资。" />
          <Table rowKey="row" size="small" columns={columns} dataSource={rows.rows} pagination={false} scroll={{ x: 'max-content' }} locale={{ emptyText: '所选范围未提供可显示内容，不表示原件为空' }} />
        </Card>}
      </Card>
    </>}
  </div>
}
