import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, DatePicker, Input, InputNumber, Select, Space, Table, Tag } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { api, ApiError } from '../api/client'
import { loadRecoveries, recoveryError, type RecoveryResult, type RecoveryBook } from '../api/annual-recoveries'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

type Mode = { kind: 'register' } | { kind: 'receipt' | 'prior_refund' | 'cancel' | 'recheck'; record: number; priorPeriod?: string }
const statusText = { open: '待收回', settled: '已结清', cancelled: '已作废', refund_due: '待退还' }
const actionText = { receipt: '实际归还', payroll_repayment: '工资扣回', cancel: '作废未采用登记', recheck: '重新核定', payroll_refund: '工资退还', prior_refund: '工资外实际退还' }
const current = (b: RecoveryBook) => b.state.assessment ?? b.state.registration
const canCancel = (b: RecoveryBook) => !b.prior_period && b.state.status !== 'cancelled' && b.state.used_by_wages.length === 0 && b.state.balance.received === '0.00' && b.state.balance.payroll_collected === '0.00' && (b.state.balance.payroll_refunded ?? '0.00') === '0.00'
const canReceive = (b: RecoveryBook) => !b.source_changed && b.state.status === 'open' && (!b.prior_period || b.state.balance.remaining !== '0.00')
const canRefundPrior = (b: RecoveryBook) => !!b.prior_period && b.state.status === 'refund_due' && (b.state.balance.refund_due ?? '0.00') !== '0.00'
const canRecheck = (b: RecoveryBook) => !b.prior_period && !!b.recheck_basis && b.state.status !== 'cancelled'
function earliestPriorPeriod(book: RecoveryBook) {
  const effective = current(book).effective_period
  const last = book.state.events[book.state.events.length - 1]?.period
  return last && last > effective ? last : effective
}
export default function AnnualRecoveryReview({ employee }: { employee: number }) {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const [year, setYear] = useState(dayjs().year()), [data, setData] = useState<RecoveryResult>(), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [mode, setMode] = useState<Mode>(), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false), [token, setToken] = useState('')
  const [source, setSource] = useState<string>(), [amount, setAmount] = useState(''), [period, setPeriod] = useState<Dayjs | null>(null)
  const [reason, setReason] = useState(''), [basis, setBasis] = useState(''), [reference, setReference] = useState(''), [formError, setFormError] = useState<unknown>(null)
  const serial = useRef(0), requestKey = useRef('')
  function clear() { setToken(''); setSource(undefined); setAmount(''); setPeriod(null); setReason(''); setBasis(''); setReference(''); setFormError(null) }
  function close() { serial.current++; setMode(undefined); setPreparing(false); clear() }
  async function refresh() {
    const id = ++serial.current
    setData(undefined); setLoading(true); setError(null)
    try { const r = await loadRecoveries(employee, year); if (alive() && id === serial.current) setData(r) }
    catch (e) { if (alive() && id === serial.current) setError(e) }
    finally { if (alive() && id === serial.current) setLoading(false) }
  }
  useEffect(() => { close(); void refresh(); return () => { serial.current++ } }, [employee, year])
  async function start(next: Mode) {
    if (!alive() || !visible || !access.can('payroll:adjust') || busy) return
    const id = ++serial.current
    clear(); setMode(next); setPreparing(true)
    requestKey.current = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
    try {
      const r = await loadRecoveries(employee, year)
      if (!alive() || id !== serial.current) return
      setData(r)
      if (r.amounts_hidden || !r.can_manage) throw recoveryError('当前不能处理年度收回，请核对角色权限。')
      if (next.kind !== 'register') {
        const book = r.books.find(v => v.record_id === next.record)
        if (!book || (book.prior_period ?? undefined) !== next.priorPeriod
          || (next.kind === 'receipt' && !canReceive(book))
          || (next.kind === 'prior_refund' && !canRefundPrior(book))
          || (next.kind === 'recheck' && !canRecheck(book))
          || (next.kind === 'cancel' && !canCancel(book)))
          throw recoveryError('原登记或余额已经变化，请关闭后重新核对。')
      }
      setToken(r.configuration_token)
    } catch (e) { if (alive() && id === serial.current) setFormError(e) }
    finally { if (alive() && id === serial.current) setPreparing(false) }
  }
  async function save() {
    if (!alive() || !visible || !access.can('payroll:adjust') || !mode || !token || preparing || busy) return
    if (!period || !reason.trim() || reason.trim() === '***'
      || (mode.kind !== 'cancel' && (!/^\d+(\.\d{1,2})?$/.test(amount) || (manualEvent && !/[1-9]/.test(amount))))
      || ((mode.kind === 'register' || mode.kind === 'recheck') && ((mode.kind === 'register' && !source) || !basis.trim() || basis.trim() === '***'))
      || (manualEvent && (!reference.trim() || reference.trim() === '***'))) {
      setFormError(recoveryError(priorPeriod ? '请填写处理月份、原因、有效金额和收退款凭据。' : '请填写处理月份、原因和有效金额；核定需选原月份并填写核对依据，实际归还须填收款凭据。')); return
    }
    const effectivePeriod = period.format('YYYY-MM')
    if (priorEarliest && effectivePeriod < priorEarliest) {
      setFormError(recoveryError(`处理月份不得早于${priorEarliest}。`)); return
    }
    const id = serial.current
    setBusy(true); setFormError(null)
    try {
      const common = { expected_configuration_token: token, request_key: requestKey.current, effective_period: effectivePeriod, reason: reason.trim() }
      if (mode.kind === 'register') {
        await api.post(`/v1/payroll/annual-recoveries/${employee}?year=${year}`, { ...common, source_id: source, receivable_amount: amount, verification_basis: basis.trim() })
      } else if (mode.kind === 'recheck') {
        await api.post(`/v1/payroll/annual-recoveries/${employee}/${mode.record}/recheck`, { ...common, receivable_amount: amount, verification_basis: basis.trim() })
      } else {
        await api.post(`/v1/payroll/annual-recoveries/${employee}/${mode.record}/events`, {
          ...common, action: mode.kind, amount: mode.kind === 'cancel' ? '0.00' : amount,
          reference: manualEvent ? reference.trim() : '', ...(priorPeriod ? { prior_period: priorPeriod } : {}),
        })
      }
      if (alive() && id === serial.current) { message.success(priorPeriod ? '原任期收退记录已保存。' : '处理记录已保存，原工资、税款和缴费保留。'); close(); void refresh() }
    } catch (e) { if (alive() && id === serial.current) { setToken(''); setFormError(e) } }
    finally { if (alive()) setBusy(false) }
  }
  const hidden = !visible || data?.amounts_hidden
  const books = hidden ? [] : data?.books ?? []
  const selected = mode && mode.kind !== 'register' ? books.find(b => b.record_id === mode.record) : undefined
  const priorPeriod = mode && mode.kind !== 'register' ? mode.priorPeriod : undefined
  const priorEarliest = priorPeriod && selected ? earliestPriorPeriod(selected) : undefined
  const manualEvent = mode?.kind === 'receipt' || mode?.kind === 'prior_refund'
  const refunding = mode?.kind === 'prior_refund'
  const hasPrior = books.some(b => b.prior_period)
  const history = books.flatMap(b => b.state.events.map(e => ({ ...e, key: `${b.record_id}:${e.id}`, original: b.state.registration.original_period, prior: !!b.prior_period })))
  const receiptTitle = (prior: boolean) => prior ? '登记原任期实际归还' : '登记年度实际归还'
  function recheckHint() {
    if (mode?.kind !== 'recheck' || !selected || !/^\d+(\.\d{1,2})?$/.test(amount)) return null
    const cents = (v: string) => { const [whole, part = ''] = v.split('.'); return BigInt(whole) * 100n + BigInt(part.padEnd(2, '0')) }
    const held = cents(selected.state.balance.received) + cents(selected.state.balance.payroll_collected) - cents(selected.state.balance.payroll_refunded ?? '0.00')
    const difference = cents(amount) - held, absolute = difference < 0n ? -difference : difference
    const shown = `${absolute / 100n}.${(absolute % 100n).toString().padStart(2, '0')}`
    return <p>{difference < 0n ? `本次核定后待退${shown}元，将计入后续未锁定工资；实际退还以工资锁定记录为准。` : difference > 0n ? `本次核定后仍需收回${shown}元。` : '本次核定后无需继续收回或退还。'}原收款和已锁定工资保留。</p>
  }
  return <Card title="年度多发款收回">
    <Alert type="info" showIcon message="请先分别核对税款和个人缴费，再核定实际需收回金额。核定不等于收款；原工资和每次处理记录保留。" />
    <Space wrap style={{ margin: '12px 0' }}>
      <label>核对年度<InputNumber aria-label="年度收回核对年度" min={1900} max={9998} precision={0} value={year} disabled={!!mode || busy}
        onChange={v => { if (v !== null && Number.isInteger(v) && v >= 1900 && v <= 9998) setYear(v) }} /></label>
      <Button disabled={loading || !!mode || busy} onClick={() => void refresh()}>重新读取年度收回</Button>
      {!hidden && <RoleButton permission="payroll:adjust" disabled={loading || busy || !!error || !data?.can_manage || !data.candidates.some(c => !c.already_registered)} onClick={() => void start({ kind: 'register' })}>核定年度需收回款</RoleButton>}
    </Space>
    {hidden ? <Alert type="info" message="当前角色的年度收回金额和核对说明已隐藏。" /> : error ? <ErrorState error={error} onRetry={() => void refresh()} /> : <>
      {data && !data.payroll_integration && <Alert type="warning" message="当前记录尚不自动从后续工资扣回，工资中扣回前还须核对处理。" />}
      {hasPrior && <Alert type="info" showIcon message="原任期多发款单独办理。请在工资外完成收款或退款，再登记凭据。本次任职的年度余额从零开始。" />}
      <Table rowKey="source_id" loading={loading} pagination={false} dataSource={data?.candidates ?? []} locale={{ emptyText: '所选年度没有可核对的多发月份' }} columns={[
        { title: '原发放月份', dataIndex: 'original_period' }, { title: '该月多发金额（元）', dataIndex: 'source_overpayment' },
        { title: '登记情况', render: (_, r) => r.already_registered ? '已有核定，请看下方记录' : '尚未核定实际需收回金额' },
      ]} />
      <Table<RecoveryBook> rowKey="record_id" dataSource={books} pagination={{ pageSize: 10 }} scroll={{ x: hasPrior ? 1280 : 1050 }} locale={{ emptyText: '尚无年度收回登记' }} columns={[
        { title: '原月份', render: (_, b) => <>{b.state.registration.original_period}{b.prior_period && <div><Tag>原任期</Tag>最后工资月 {b.prior_period}</div>}</> },
        { title: '原核定需收回（元）', render: (_, b) => b.state.registration.receivable_amount },
        { title: '当前核定需收回（元）', render: (_, b) => current(b).receivable_amount },
        { title: '实际已归还（元）', render: (_, b) => b.state.balance.received }, { title: '工资已扣回（元）', render: (_, b) => b.state.balance.payroll_collected },
        { title: '工资已退还（元）', render: (_, b) => b.state.balance.payroll_refunded ?? '未发生' },
        ...(hasPrior ? [{ title: '工资外已退还（元）', render: (_: unknown, b: RecoveryBook) => b.state.balance.manual_refunded ?? '未发生' }] : []),
        { title: '剩余待退（元）', render: (_, b) => b.state.balance.refund_due ?? '未发生' },
        { title: '剩余待收（元）', render: (_, b) => b.state.balance.remaining }, { title: '状态', render: (_, b) => <Tag>{b.state.status === 'settled' && current(b).receivable_amount === '0.00' ? '核定无需收回' : statusText[b.state.status]}</Tag> },
        { title: '核对说明', render: (_, b) => <>{current(b).verification_basis}{b.source_changed && <p>原工资或任职依据已变化，继续收款前须重新核对。</p>}</> },
        { title: '操作', render: (_, b) => <Space>
          {!!b.recheck_basis && <RoleButton permission="payroll:adjust" disabled={!data?.can_manage || busy || loading || !canRecheck(b)} onClick={() => void start({ kind: 'recheck', record: b.record_id })}>重新核定收回及待退款</RoleButton>}
          {(!b.prior_period || canReceive(b)) && <RoleButton permission="payroll:adjust" disabled={!data?.can_manage || busy || loading || !canReceive(b)}
            onClick={() => void start({ kind: 'receipt', record: b.record_id, priorPeriod: b.prior_period ?? undefined })}>{receiptTitle(!!b.prior_period)}</RoleButton>}
          {b.prior_period && canRefundPrior(b) && <RoleButton permission="payroll:adjust" disabled={!data?.can_manage || busy || loading}
            onClick={() => void start({ kind: 'prior_refund', record: b.record_id, priorPeriod: b.prior_period ?? undefined })}>登记原任期实际退还</RoleButton>}
          {!b.prior_period && <RoleButton permission="payroll:adjust" disabled={!data?.can_manage || busy || loading || !canCancel(b)} onClick={() => void start({ kind: 'cancel', record: b.record_id })}>作废未采用登记</RoleButton>}
        </Space> },
      ]} />
      <Table rowKey="key" dataSource={history} pagination={{ pageSize: 10 }} locale={{ emptyText: '尚无收回处理记录' }} columns={[
        { title: '原月份', render: (_, e) => <>{e.original}{e.prior && <Tag>原任期</Tag>}</> }, { title: '处理月份', dataIndex: 'period' }, { title: '处理方式', render: (_, e) => actionText[e.action] },
        { title: '金额（元）', dataIndex: 'amount' }, { title: '原因', dataIndex: 'reason' }, { title: '凭据或核对依据', render: (_, e) => e.action === 'payroll_refund' || e.action === 'payroll_repayment' ? '已保留对应工资依据' : e.reference },
      ]} />
    </>}
    <RoleModal permission="payroll:adjust" title={mode?.kind === 'register' ? '核定年度需收回金额' : mode?.kind === 'receipt' ? receiptTitle(!!priorPeriod) : refunding ? '登记原任期实际退还' : mode?.kind === 'recheck' ? '重新核定收回及待退款' : '作废未采用的年度登记'}
      open={!!mode} onCancel={close} onOk={() => void save()} okText="确认保存处理记录" confirmLoading={busy}
      okButtonProps={{ disabled: !token || preparing || busy }} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} destroyOnClose>
      {preparing ? <p>{priorPeriod ? '正在重新读取原任期收退记录，请稍候…' : '正在重新核对原工资和剩余待收款，请稍候…'}</p> : <Space direction="vertical" style={{ width: '100%' }}>
        {mode?.kind === 'register' ? <>
          <label>原多发月份<Select aria-label="年度收回原月份" style={{ width: '100%' }} value={source} disabled={busy} onChange={setSource}
            options={(data?.candidates ?? []).filter(c => !c.already_registered).map(c => ({ value: c.source_id, label: `${c.original_period}（原多发${c.source_overpayment}元）` }))} /></label>
          <Input.TextArea aria-label="年度金额核对依据" placeholder="说明税款和个人缴费分别核对后的结果" value={basis} disabled={busy} maxLength={500} onChange={e => setBasis(e.target.value)} />
        </> : <p>原月份 {selected?.state.registration.original_period ?? '待核对'}，{refunding ? '剩余待退' : '剩余待收'} {refunding ? selected?.state.balance.refund_due ?? '待核对' : selected?.state.balance.remaining ?? '待核对'} 元。</p>}
        {priorEarliest && <p>请登记已在工资外完成的{refunding ? '退款' : '收款'}。处理月份最早可选 {priorEarliest}。</p>}
        {mode?.kind === 'recheck' && <>
          <p>原月份本次多发额：{selected?.recheck_basis?.source_overpayment ?? '待核对'}元；请填写分别核对税款和个人缴费后的实际需收回金额。</p>
          <Input.TextArea aria-label="年度金额核对依据" placeholder="说明补齐了哪些资料，以及税款和个人缴费的核对结果" value={basis} disabled={busy} maxLength={500} onChange={e => setBasis(e.target.value)} />
        </>}
        {mode?.kind !== 'cancel' && <label>{mode?.kind === 'register' || mode?.kind === 'recheck' ? '核定需收回金额（元）' : refunding ? '本次实际退还金额（元）' : '本次实际归还金额（元）'}<InputNumber<string> aria-label="年度收回处理金额" stringMode min={mode?.kind === 'register' || mode?.kind === 'recheck' ? '0' : '0.01'} precision={2} style={{ width: '100%' }} value={amount} disabled={busy} onChange={v => setAmount(v ?? '')} /></label>}
        {recheckHint()}
        {(mode?.kind === 'register' || mode?.kind === 'recheck') && <p>如已核对确实无需收回，请明确填写0元并说明依据；留空不代表0元。</p>}
        {mode?.kind === 'cancel' && <Alert type="warning" message="仅作废没有实际归还、也未用于工资的错误登记。作废不是减免，不删除原记录。" />}
        <label>处理月份<DatePicker aria-label="年度收回处理月份" picker="month" style={{ width: '100%' }} value={period} disabled={busy} onChange={setPeriod} /></label>
        <Input.TextArea aria-label="年度收回处理原因" placeholder="填写本次处理的原因" rows={3} maxLength={500} value={reason} disabled={busy} onChange={e => setReason(e.target.value)} />
        {manualEvent && <Input aria-label={refunding ? '原任期实际退还凭据' : '年度实际归还凭据'} placeholder={`填写已经核对的${refunding ? '退款' : '收款'}凭据编号`} maxLength={200} value={reference} disabled={busy} onChange={e => setReference(e.target.value)} />}
      </Space>}
      {!!formError && <Alert type="error" showIcon message="年度收回处理记录尚未保存"
        description={formError instanceof ApiError ? formError.message : '请关闭本窗口后重新打开，再核对并保存；仍未完成时请联系管理员。'} />}
    </RoleModal>
  </Card>
}
