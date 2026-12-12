import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, DatePicker, Input, InputNumber, Select, Space, Table } from 'antd'
import type { Dayjs } from 'dayjs'
import { api, ApiError } from '../api/client'
import { balanceError, loadBalance, type BalanceResult, type ReviewAction } from '../api/annual-balances'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

const actions = { recover: '核定收回', waive: '核定减免', receipt: '登记实际归还' }
const currentTerm = 'current'
const accessRefused = (error: unknown) => error instanceof ApiError && [401, 403, 404].includes(error.status)

export default function AnnualBalanceReview({ employee }: { employee: number }) {
  return <EmployeeBalanceReview key={employee} employee={employee} />
}

function EmployeeBalanceReview({ employee }: { employee: number }) {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const canAdjust = access.can('payroll:adjust')
  const [priorPeriod, setPriorPeriod] = useState<string | null>(null)
  const [priorPeriods, setPriorPeriods] = useState<string[]>([])
  const [data, setData] = useState<BalanceResult>(), [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(false)
  const [open, setOpen] = useState(false), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false), [token, setToken] = useState('')
  const [source, setSource] = useState<string>(), [action, setAction] = useState<ReviewAction>('recover'), [amount, setAmount] = useState('')
  const [period, setPeriod] = useState<Dayjs | null>(null), [reason, setReason] = useState(''), [reference, setReference] = useState('')
  const [formError, setFormError] = useState<unknown>(null), serial = useRef(0), requestKey = useRef('')
  function clearTerms() {
    setPriorPeriod(null)
    setPriorPeriods([])
  }
  function acceptBalance(result: BalanceResult) {
    setData(result)
    setPriorPeriods(result.prior_periods)
  }
  async function refresh(selectedPeriod = priorPeriod) {
    const request = ++serial.current
    setLoading(true); setData(undefined); setError(null)
    try {
      const r = await loadBalance(employee, selectedPeriod)
      if (alive() && request === serial.current) acceptBalance(r)
    } catch (e) {
      if (alive() && request === serial.current) {
        if (accessRefused(e)) clearTerms()
        setError(e)
      }
    }
    finally { if (alive() && request === serial.current) setLoading(false) }
  }
  useEffect(() => { void refresh(null); return () => { serial.current++ } }, [employee])
  function resetForm() {
    setToken(''); setFormError(null); setSource(undefined); setAmount(''); setReason(''); setReference(''); setPeriod(null); setAction('recover')
    requestKey.current = ''
  }
  function close() {
    serial.current++
    setOpen(false); setPreparing(false); resetForm()
  }
  function selectTerm(value: string) {
    if (!visible || busy || (value !== currentTerm && !priorPeriods.includes(value))) return
    const selectedPeriod = value === currentTerm ? null : value
    close()
    setPriorPeriod(selectedPeriod)
    void refresh(selectedPeriod)
  }
  async function start() {
    if (!alive() || !visible || !canAdjust || !data?.can_review || open || busy) return
    const request = ++serial.current
    resetForm(); setOpen(true); setPreparing(true)
    requestKey.current = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
    try {
      const r = await loadBalance(employee, priorPeriod)
      if (!alive() || request !== serial.current) return
      acceptBalance(r)
      if (r.amounts_hidden) { close(); return }
      if (!r.can_review || !r.state) {
        setFormError(balanceError('请先锁定所选任期的最后计薪月份，并核对当前角色的核定权限。'))
        return
      }
      setToken(r.configuration_token)
    } catch (e) {
      if (!alive() || request !== serial.current) return
      setData(undefined); setError(e)
      if (accessRefused(e)) { clearTerms(); close(); return }
      setFormError(e)
    }
    finally { if (alive() && request === serial.current) setPreparing(false) }
  }
  async function save() {
    if (!alive() || !visible || !canAdjust || !data?.can_review || data.prior_period !== priorPeriod
      || token !== data.configuration_token || preparing || busy) return
    const selectedSource = data.state?.balances.find(row => row.source_id === source && row.remaining !== '0.00')
    if (!selectedSource || !period || !reason.trim() || !/^\d+(\.\d{1,2})?$/.test(amount) || !/[1-9]/.test(amount)
      || (action === 'receipt' && !reference.trim())) {
      setFormError(balanceError('请选择原项目和处理月份，填写大于0的金额、原因；实际归还还须填写凭据。')); return
    }
    const request = serial.current
    setBusy(true); setFormError(null)
    try {
      await api.post(`/v1/payroll/annual-balances/${employee}`, { expected_configuration_token: token, request_key: requestKey.current,
        ...(priorPeriod === null ? {} : { prior_period: priorPeriod }),
        source_id: selectedSource.source_id, action, amount, reason: reason.trim(), reference: action === 'receipt' ? reference.trim() : '', effective_period: period.format('YYYY-MM') })
      if (alive() && request === serial.current) {
        message.success(priorPeriod === null ? '核定记录已保存，原工资保留。后续工资会重新核对余额。' : '原任期核定已保存，请单独核对这段任期的待收款和实际归还。')
        close(); void refresh(priorPeriod)
      }
    } catch (e) {
      if (!alive() || request !== serial.current) return
      if (accessRefused(e)) { close(); clearTerms(); setData(undefined); setError(e); return }
      setToken(''); setFormError(e)
    }
    finally { if (alive()) setBusy(false) }
  }
  const hidden = !visible || data?.amounts_hidden
  const historical = priorPeriod !== null
  const rows = hidden ? [] : data?.state?.balances.map(r => ({ ...r, ...data.state!.sources.find(s => s.source_id === r.source_id) })) ?? []
  return <Card title="离职待扣款核定">
    <Alert type="info" showIcon message={!hidden && historical
      ? '返聘后的年度工资从零开始计算。原任期的待收款、减免和实际归还由薪资专员单独核对和登记。'
      : '核定收回不等于已经收款。减免、实际归还和工资扣回分别记录，原工资、税额和缴费记录保留。'} />
    <Space wrap style={{ margin: '12px 0' }}>
      {!hidden && (priorPeriods.length > 0 || historical) && <Select<string> aria-label="待扣款任期" placeholder="选择任期" style={{ minWidth: 255 }}
        value={priorPeriod === null ? currentTerm : priorPeriods.includes(priorPeriod) ? priorPeriod : undefined} disabled={busy} onChange={selectTerm}
        options={[{ value: currentTerm, label: '本次任职' }, ...priorPeriods.map(value => ({ value, label: `原任期（最后一笔工资 ${value}）` }))]} />}
      <Button disabled={loading || busy || open} onClick={() => void refresh()}>重新读取待扣款</Button>
      {!hidden && <RoleButton permission="payroll:adjust" disabled={loading || busy || open || !data?.can_review || !!error} onClick={() => void start()}>新增核定记录</RoleButton>}
    </Space>
    {hidden ? <Alert type="info" message="当前角色的待扣金额和核定说明已隐藏。" /> : error ? <ErrorState error={error} onRetry={() => void refresh()} /> : <>
      {!loading && !data?.can_review && <p>{!canAdjust ? '当前仅供核对。请由有权限的薪资专员处理剩余待扣款。'
        : historical ? '当前仅供核对。须先完成原任期最后计薪月份的工资锁定，再处理剩余待扣款。'
        : '当前仅供核对。须先完成离职月份工资锁定，再由有权限的薪资专员处理剩余待扣款。'}</p>}
      <Table rowKey="source_id" loading={loading} dataSource={rows} pagination={false} locale={{ emptyText: '没有可核对的剩余待扣项目' }} columns={[
        { title: '原月份', dataIndex: 'period' }, { title: '原项目说明', dataIndex: 'label' }, { title: '剩余待处理（元）', dataIndex: 'remaining' },
        { title: '其中已核定待收回（元）', dataIndex: 'recoverable' }, { title: '已减免（元）', dataIndex: 'waived' },
        { title: '实际已归还（元）', dataIndex: 'received' }, { title: '工资已扣回（元）', dataIndex: 'payroll_collected' },
      ]} />
      <Table rowKey="event_id" style={{ marginTop: 16 }} dataSource={data?.events ?? []} pagination={{ pageSize: 10 }} locale={{ emptyText: '尚无核定记录' }} columns={[
        { title: '处理月份', dataIndex: 'effective_period' }, { title: '处理方式', render: (_, r) => actions[r.action] },
        { title: '金额（元）', dataIndex: 'amount' }, { title: '处理原因', dataIndex: 'reason' }, { title: '实际归还凭据', dataIndex: 'reference' },
      ]} />
    </>}
    {!hidden && <RoleModal permission="payroll:adjust" title="新增待扣款核定记录" open={open} onCancel={close} onOk={() => void save()} okText="确认保存核定"
      confirmLoading={busy} okButtonProps={{ disabled: !token || preparing || busy }} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} destroyOnClose>
      {preparing ? <p>正在重新核对原工资和待扣余额，请稍候…</p> : <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="warning" message={historical
          ? '请逐项核对原任期余额，处理月份须晚于原任期最后一笔锁定工资。登记归还前请核对收款凭据。'
          : '请按每项原来源分别核定。请填写尚未锁定的处理月份，登记归还前请核对实际收款凭据。'} />
        <Select aria-label="核定原项目" placeholder="选择原待扣项目" style={{ width: '100%' }} disabled={busy} value={source} onChange={setSource}
          options={rows.filter(r => r.remaining !== '0.00').map(r => ({ value: r.source_id, label: `${r.period} ${r.label}（剩余${r.remaining}元）` }))} />
        <Select aria-label="核定处理方式" style={{ width: '100%' }} value={action} disabled={busy} onChange={setAction} options={Object.entries(actions).map(([value, label]) => ({ value, label }))} />
        <label>本次处理金额（元）<InputNumber<string> aria-label="核定金额" placeholder="填写金额" style={{ width: '100%' }} stringMode min="0.01" precision={2} value={amount} disabled={busy} onChange={v => setAmount(v ?? '')} /></label>
        <label>处理月份<DatePicker aria-label="核定处理月份" style={{ width: '100%' }} picker="month" placeholder={historical ? '选择实际处理月份' : '选择尚未锁定的处理月份'} value={period} disabled={busy} onChange={setPeriod} /></label>
        <Input.TextArea aria-label="核定原因" placeholder="填写核对结果和处理原因" rows={3} maxLength={500} value={reason} disabled={busy} onChange={e => setReason(e.target.value)} />
        {action === 'receipt' && <Input aria-label="实际归还凭据" placeholder="已核对的收款凭据编号" maxLength={200} value={reference} disabled={busy} onChange={e => setReference(e.target.value)} />}
        <p>本次{actions[action]}，金额{amount || '未填写'}元，处理月份{period?.format('YYYY年M月') ?? '未选择'}。{historical
          ? '本次处理只计入原任期的手工核对记录。' : '保存后保留记录，后续工资重新核对余额。'}</p>
      </Space>}
      {!!formError && <Alert type="error" showIcon message="待扣款核定记录尚未保存"
        description={formError instanceof ApiError ? formError.message : '请关闭本窗口后重新打开，再核对并保存；仍未完成时请联系管理员。'} />}
    </RoleModal>}
  </Card>
}
