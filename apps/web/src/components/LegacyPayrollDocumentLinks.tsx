import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Input, InputNumber, Select, Space, Table, Tag } from 'antd'
import dayjs from 'dayjs'
import { ApiError } from '../api/client'
import { documentId } from '../api/payroll-source-documents'
import { checkedPositions, LINK_AMOUNTS, linkError, loadLegacyDocumentLinks, saveLegacyDocumentLink,
  type DocumentAnchor, type DocumentPositions, type LegacyDocumentLinks, type LegacyDocumentWage, type LinkAmountKey, type SaveWageDocumentLink, type WageDocumentLink } from '../api/legacy-payroll-document-links'
import { sourceMoney, sourceMonth } from '../api/annual-opening-sources'
import { newRequestId } from '../utils/request-id'
import { useCurrentPage } from '../utils/use-current-page'
import { RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'

type AnchorDraft = Omit<DocumentAnchor, 'sheet_index' | 'row'> & { sheet: number; row: number | null }
type ItemDraft = AnchorDraft & { identity_kind: 'label' | 'original_item_id'; identity_coordinate: string; amount_coordinate: string }
type Draft = { document_id: string; wage: AnchorDraft; amounts: DocumentPositions['wage']['amounts']; items: ItemDraft[]; reason: string }
const amountKeys = Object.keys(LINK_AMOUNTS) as LinkAmountKey[]
const statusLabel = { UNLINKED: '未登记原件位置', LINKED: '原件位置已核对', HISTORY: '保留的历史记录', NEEDS_REVIEW: '待核对' }
const blankAnchor = (): AnchorDraft => ({ sheet: 1, row: null, employee_number_kind: 'original', employee_number_coordinate: '', period_coordinate: '' })
const draftAnchor = (v: DocumentAnchor): AnchorDraft => ({ sheet: v.sheet_index + 1, row: v.row, employee_number_kind: v.employee_number_kind,
  employee_number_coordinate: v.employee_number_coordinate, period_coordinate: v.period_coordinate })
function draftFor(wage: LegacyDocumentWage): Draft {
  const last = wage.links.at(-1), positions = last?.integrity_verified ? last.positions : null
  return { document_id: positions ? last!.document_id : '', wage: positions ? draftAnchor(positions.wage) : blankAnchor(),
    amounts: Object.fromEntries(amountKeys.map(key => [key, positions ? { ...positions.wage.amounts[key] } : { coordinate: '', label_coordinate: '' }])) as Draft['amounts'],
    items: wage.income_items.map(item => { const old = positions?.items.find(p => p.item_key === item.item_key && p.original_item_id === item.original_item_id)
      return old ? { ...draftAnchor(old), identity_kind: old.identity_kind, identity_coordinate: old.identity_coordinate, amount_coordinate: old.amount_coordinate }
        : { ...blankAnchor(), identity_kind: 'label', identity_coordinate: '', amount_coordinate: '' } }), reason: '' }
}
const coordinateInput = (label: string, value: string, onChange: (value: string) => void, disabled: boolean) => <label>{label}<Input aria-label={label}
  value={value} placeholder="例如 A2" disabled={disabled} style={{ width: 120 }} onChange={event => onChange(event.target.value.trim().toUpperCase())} /></label>
function AnchorFields({ name, value, change, disabled }: { name: string; value: AnchorDraft; change: (v: Partial<AnchorDraft>) => void; disabled: boolean }) {
  return <Space wrap>
    <label>第几张表<InputNumber aria-label={`${name}第几张表`} min={1} precision={0} value={value.sheet} disabled={disabled} onChange={v => { if (v !== null) change({ sheet: v }) }} /></label>
    <label>员工所在行<InputNumber aria-label={`${name}员工所在行`} min={1} precision={0} value={value.row} disabled={disabled} onChange={v => change({ row: v })} /></label>
    <label>工号类型<Select aria-label={`${name}工号类型`} value={value.employee_number_kind} disabled={disabled} style={{ width: 140 }}
      options={[{ value: 'original', label: '原系统工号' }, { value: 'system', label: '本系统工号' }]} onChange={v => change({ employee_number_kind: v })} /></label>
    {coordinateInput(`${name}工号格`, value.employee_number_coordinate, v => change({ employee_number_coordinate: v }), disabled)}
    {coordinateInput(`${name}月份格`, value.period_coordinate, v => change({ period_coordinate: v }), disabled)}
  </Space>
}
function PositionHistory({ link, wage }: { link: WageDocumentLink; wage: LegacyDocumentWage }) {
  if (!link.integrity_verified || !link.positions) return <Alert type="warning" message="这份记录的原件位置暂未核对完整，旧记录仍保留。" />
  const p = link.positions
  return <Space direction="vertical" style={{ width: '100%' }}>
    <p>原件保管编号：{link.document_id}</p>
    <p>工资合计：第{p.wage.sheet_index + 1}张表，第{p.wage.row}行；{p.wage.employee_number_kind === 'original' ? '原系统工号' : '本系统工号'}在{p.wage.employee_number_coordinate}，月份在{p.wage.period_coordinate}。</p>
    {amountKeys.map(key => <span key={key}>{LINK_AMOUNTS[key]}：金额在{p.wage.amounts[key].coordinate}，栏目标题在{p.wage.amounts[key].label_coordinate}。</span>)}
    {p.items.map((item, index) => <span key={item.item_key}>{wage.income_items.find(v => v.item_key === item.item_key)?.label ?? `收入项目${index + 1}`}：第{item.sheet_index + 1}张表，第{item.row}行；金额在{item.amount_coordinate}，{item.identity_kind === 'label' ? '项目名称' : '原项目编号'}在{item.identity_coordinate}；工号在{item.employee_number_coordinate}，月份在{item.period_coordinate}。</span>)}
  </Space>
}

export default function LegacyPayrollDocumentLinks({ employee }: { employee: number }) {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const allowed = access.can('payroll:read') && access.can('payroll:document_read') && access.canView('payroll:view_amount', 'payroll')
  const canWrite = allowed && access.can('salary:write') && access.can('payroll:document_register')
  const rights = useRef({ allowed, canWrite }); rights.current = { allowed, canWrite }
  const [year, setYear] = useState(dayjs().year()), [month, setMonth] = useState<number | null>(null), [page, setPage] = useState(1), [reload, setReload] = useState(0)
  const [data, setData] = useState<LegacyDocumentLinks>(), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false)
  const [selected, setSelected] = useState<LegacyDocumentWage>(), [draft, setDraft] = useState<Draft>(), [formError, setFormError] = useState<unknown>(null)
  const historySerial = useRef(0), serial = useRef(0), requestKey = useRef(''), retry = useRef<SaveWageDocumentLink | null>(null)
  function close() { serial.current++; setOpen(false); setPreparing(false); setSelected(undefined); setDraft(undefined); setFormError(null); setUncertain(false); retry.current = null; requestKey.current = '' }
  useEffect(() => {
    const request = ++historySerial.current
    setData(undefined); setError(null); setLoading(allowed)
    if (allowed) loadLegacyDocumentLinks(employee, year, month, page).then(value => { if (alive() && request === historySerial.current) setData(value) }, e => { if (alive() && request === historySerial.current) setError(e) })
      .finally(() => { if (alive() && request === historySerial.current) setLoading(false) })
    return () => { historySerial.current++ }
  }, [employee, year, month, page, reload, allowed, alive])
  useEffect(() => { close(); setPage(1); return () => { serial.current++ } }, [employee, year, month, allowed, canWrite])
  async function start(row: LegacyDocumentWage) {
    if (!alive() || !rights.current.canWrite || busy) return
    const request = ++serial.current
    setOpen(true); setPreparing(true); setSelected(undefined); setDraft(undefined); setFormError(null); setUncertain(false); retry.current = null
    requestKey.current = newRequestId()
    try {
      const fresh = await loadLegacyDocumentLinks(employee, year, month, page)
      if (!alive() || request !== serial.current || !rights.current.canWrite) return
      setData(fresh)
      const current = fresh.items.find(w => w.wage_version_id === row.wage_version_id)
      if (!fresh.can_link || !current?.can_link) throw linkError('这份工资暂不能登记原件位置，请重新查看当前说明后再试。')
      setSelected(current); setDraft(draftFor(current))
    } catch (e) { if (alive() && request === serial.current) setFormError(e) }
    finally { if (alive() && request === serial.current) setPreparing(false) }
  }
  function edit(values: Partial<Draft>) { setDraft(old => old ? { ...old, ...values } : old) }
  function editItem(index: number, values: Partial<ItemDraft>) { setDraft(old => old ? { ...old, items: old.items.map((item, n) => n === index ? { ...item, ...values } : item) } : old) }
  async function save() {
    if (!alive() || !rights.current.canWrite || !selected?.can_link || !draft || busy || preparing) return
    const request = serial.current
    let body = retry.current
    try {
      if (!body) {
        if (!documentId(draft.document_id.trim()) || !draft.reason.trim()) throw linkError('请填写完整的原件保管编号和本次登记说明。')
        const position = (v: AnchorDraft): DocumentAnchor => ({ sheet_index: v.sheet - 1, row: v.row!, employee_number_kind: v.employee_number_kind,
          employee_number_coordinate: v.employee_number_coordinate, period_coordinate: v.period_coordinate })
        const positions = checkedPositions({ wage: { ...position(draft.wage), amounts: draft.amounts }, items: selected.income_items.map((item, index) => ({
          ...position(draft.items[index]), item_key: item.item_key, original_item_id: item.original_item_id,
          identity_kind: draft.items[index].identity_kind, identity_coordinate: draft.items[index].identity_coordinate, amount_coordinate: draft.items[index].amount_coordinate,
        })) })
        body = { wage_version_id: selected.wage_version_id, expected_wage_digest: selected.source_digest, document_id: draft.document_id.trim(), positions,
          request_key: requestKey.current, reason: draft.reason.trim(), expected_previous_digest: selected.expected_previous_digest }
        retry.current = body
      }
    } catch (e) { setFormError(e); return }
    setBusy(true); setFormError(null)
    try {
      const saved = await saveLegacyDocumentLink(employee, year, body)
      if (!alive() || request !== serial.current || !rights.current.canWrite) return
      message.success(saved.idempotent ? '已找到上次登记记录，没有重复保存。' : '原件位置已另存，旧记录保留；没有计算或发放工资。')
      close(); setReload(n => n + 1)
    } catch (e) {
      if (!alive() || request !== serial.current) return
      setFormError(e)
      if (e instanceof ApiError && (e.status === 0 || e.status >= 500 || e.code === 'LEGACY_DOCUMENT_LINK_RESPONSE_INCOMPLETE')) setUncertain(true)
      else { setSelected(undefined); setDraft(undefined); retry.current = null; setUncertain(false) }
    } finally { if (alive()) setBusy(false) }
  }
  if (!allowed) return <Alert type="info" showIcon message="查看逐月原件位置需要工资查看、原件查看和完整金额显示权限。请联系管理员核对。" />
  const current = data?.employee_id === employee && data.year === year && data.month === month ? data : undefined
  const locked = busy || uncertain
  return <Card title="逐月原工资的原件位置">
    <Alert type="info" showIcon message="按员工和月份核对原工资在原件中的位置。登记或更正会另存记录，不改旧工资，也不会计算或发放工资。"
      description="请先在“工资原件”保管文件，再填写保管编号及实际单元格。登记位置不表示这份工资已核定或会计入本次工资；查看原件仍需相应权限。" />
    <Space wrap style={{ margin: '12px 0' }}>
      <label>年份<InputNumber aria-label="原件位置年份" min={1900} max={9998} precision={0} value={year} disabled={open || busy} onChange={v => { if (v !== null) { setYear(v); setPage(1) } }} /></label>
      <Select aria-label="原件位置月份" placeholder="全年" allowClear style={{ width: 130 }} value={month ?? undefined} disabled={open || busy}
        options={Array.from({ length: 12 }, (_, i) => ({ value: i + 1, label: `${i + 1}月` }))} onChange={v => { setMonth(v ?? null); setPage(1) }} />
      <Button disabled={loading || open || busy} onClick={() => setReload(n => n + 1)}>刷新原件位置</Button>
      {current?.can_register_originals && access.can('payroll:document_register') && <Button href="/payroll/source-documents">去保管工资原件</Button>}
    </Space>
    {!canWrite && <Alert type="info" message="当前只能查看，不能登记或更正原件位置。" />}
    {loading && <p role="status">正在读取原工资和原件位置，请稍候…</p>}
    {error != null && <ErrorState error={error} onRetry={() => setReload(n => n + 1)} />}
    {current && <><Alert type="info" showIcon message={current.message} />
      <Table<LegacyDocumentWage> rowKey="wage_version_id" size="small" dataSource={current.items} scroll={{ x: 900 }}
        pagination={{ current: page, pageSize: 20, total: current.total, showSizeChanger: false, onChange: n => { if (!open) setPage(n) } }}
        locale={{ emptyText: '所选年份和月份暂无可查看的原工资记录' }} columns={[
          { title: '工资月份', render: (_, row) => sourceMonth(row.period) },
          { title: '原工资单号', dataIndex: 'original_wage_key' }, { title: '来源系统', dataIndex: 'source_system' },
          { title: '来源记录', render: (_, row) => `第${row.source_version}版${row.source_current ? '（当前）' : '（历史）'}` },
          { title: '应发工资（元）', render: (_, row) => row.amounts ? sourceMoney(row.amounts.gross_income) : '待补原资料' },
          { title: '原件情况', render: (_, row) => <Tag>{statusLabel[row.status]}</Tag> },
          { title: '操作', render: (_, row) => canWrite && current.can_link && row.can_link ? <Button disabled={open || busy} onClick={() => void start(row)}>{row.links.length ? '更正原件位置' : '登记原件位置'}</Button> : '仅查看' },
        ]} expandable={{ expandIcon: ({ expanded, onExpand, record }) => <Button type="link" aria-label={`${expanded ? '收起' : '查看'}原工资版本${record.wage_version_id}的位置历史`} onClick={e => onExpand(record, e)}>{expanded ? '收起历史' : '查看位置历史'}</Button>,
          expandedRowRender: wage => <Space direction="vertical" style={{ width: '100%' }}><Alert type={wage.status === 'NEEDS_REVIEW' ? 'warning' : 'info'} message={wage.message} />
            {!wage.links.length && <p>还没有原件位置记录；资料不齐时请先补齐，不表示没有工资或没有年度款。</p>}
            {wage.links.map(link => <Card key={link.id} size="small" title={`第${link.version}次登记 · ${statusLabel[link.status]}`}>
              <p>登记时间：{dayjs(link.created_at).format('YYYY年M月D日 HH:mm')}；登记人编号：{link.created_by}。</p><p>登记说明：{link.reason}</p>
              <Alert type={link.integrity_verified ? 'info' : 'warning'} message={link.message} /><PositionHistory link={link} wage={wage} />
            </Card>)}
          </Space> }} />
    </>}
    <RoleModal permission="salary:write" title={selected?.links.length ? '更正原件位置并另存' : '登记原件位置'} width={1050} open={open}
      onCancel={close} onOk={() => void save()} okText={uncertain ? '重试本次登记' : '核对后另存'} confirmLoading={busy}
      okButtonProps={{ disabled: !draft || preparing || busy }} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} destroyOnClose>
      {preparing && <p role="status">正在重新读取原工资，请稍候…</p>}
      {formError != null && <Alert type="warning" showIcon message={uncertain ? '暂时无法确认登记结果' : '本次尚未保存'}
        description={uncertain ? '请重试本次登记，系统会查找同一次提交的结果，不会重复另存。' : formError instanceof ApiError ? formError.message : '暂时无法读取完整资料，请关闭后重新登记。'} />}
      {selected && draft && <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Alert type="info" showIcon message={`${sourceMonth(selected.period)}，原工资单号${selected.original_wage_key}，来源第${selected.source_version}版。请逐项填写原表中的实际位置，不用姓名猜工号，也不要用公式显示的结果代替原数值。`} />
        <label>原件保管编号<Input aria-label="关联原件保管编号" value={draft.document_id} disabled={locked} onChange={e => edit({ document_id: e.target.value })} /></label>
        <Card size="small" title="工资合计所在位置">
          <AnchorFields name="工资合计" value={draft.wage} disabled={locked} change={v => edit({ wage: { ...draft.wage, ...v } })} />
          <p>工号格和金额格应在员工所在行；月份格可填原表中明确的月份标题。</p>
          {amountKeys.map(key => <Space key={key} wrap style={{ display: 'flex', marginTop: 8 }}><span>{LINK_AMOUNTS[key]}：{selected.amounts ? sourceMoney(selected.amounts[key]) : '待补原资料'}元</span>
            {coordinateInput(`${LINK_AMOUNTS[key]}金额格`, draft.amounts[key].coordinate, v => edit({ amounts: { ...draft.amounts, [key]: { ...draft.amounts[key], coordinate: v } } }), locked)}
            {coordinateInput(`${LINK_AMOUNTS[key]}栏目标题格`, draft.amounts[key].label_coordinate, v => edit({ amounts: { ...draft.amounts, [key]: { ...draft.amounts[key], label_coordinate: v } } }), locked)}</Space>)}
        </Card>
        {selected.income_items.map((item, index) => <Card size="small" key={item.item_key} title={`${item.label}（${sourceMoney(item.amount)}元）`}>
          <Button disabled={locked || !draft.wage.row || !draft.wage.employee_number_coordinate || !draft.wage.period_coordinate} onClick={() => editItem(index, { ...draft.wage })}>沿用上方工作表、行号、工号和月份位置</Button>
          <AnchorFields name={`项目${index + 1}`} value={draft.items[index]} disabled={locked} change={v => editItem(index, v)} />
          <Space wrap style={{ marginTop: 8 }}><label>用什么对应原项目<Select aria-label={`项目${index + 1}对应方式`} value={draft.items[index].identity_kind} disabled={locked} style={{ width: 160 }}
            options={[{ value: 'label', label: `项目名称：${item.label}` }, { value: 'original_item_id', label: `原项目编号：${item.original_item_id}` }]} onChange={v => editItem(index, { identity_kind: v })} /></label>
            {coordinateInput(`项目${index + 1}名称或编号格`, draft.items[index].identity_coordinate, v => editItem(index, { identity_coordinate: v }), locked)}
            {coordinateInput(`项目${index + 1}金额格`, draft.items[index].amount_coordinate, v => editItem(index, { amount_coordinate: v }), locked)}</Space>
        </Card>)}
        <label>本次登记或更正说明<Input.TextArea aria-label="原件位置登记说明" maxLength={500} value={draft.reason} disabled={locked} onChange={e => edit({ reason: e.target.value })} /></label>
      </Space>}
    </RoleModal>
  </Card>
}
