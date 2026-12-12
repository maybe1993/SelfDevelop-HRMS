import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Checkbox, Input, InputNumber, Select, Space, Table } from 'antd'
import dayjs from 'dayjs'
import { api, ApiError } from '../api/client'
import { annualPlanError, loadAnnualPlans, percentUnits, ratioValue, checkedOpening, openingInput, type OpeningInput, type AnnualPlan, type AnnualPriorReview } from '../api/annual-payment-plans'
import AnnualOpeningEditor from './AnnualOpeningEditor'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

export default function AnnualPaymentPlans({ employee }: { employee: number }) {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const [year, setYear] = useState(dayjs().year()), [reload, setReload] = useState(0)
  const [rows, setRows] = useState<AnnualPlan[]>([]), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false)
  const [configuration, setConfiguration] = useState<{ employee: number; year: number; token: string; priorReviews: AnnualPriorReview[] } | null>(null)
  const [confirmedPlans, setConfirmedPlans] = useState<number[]>([])
  const [formError, setFormError] = useState<unknown>(null)
  const [months, setMonths] = useState<{ month?: number; percent: string }[]>([{ percent: '' }]), [reason, setReason] = useState('')
  const serial = useRef(0)
  const [opening, setOpening] = useState<OpeningInput | null>(null), [originalOpening, setOriginalOpening] = useState<OpeningInput | null>(null)
  const [openingRequired, setOpeningRequired] = useState(false), [openingLocked, setOpeningLocked] = useState(false), [legacyThrough, setLegacyThrough] = useState<string | null>()
  const currentConfiguration = visible && configuration?.employee === employee && configuration.year === year ? configuration : null
  const priorReviews = currentConfiguration?.priorReviews ?? []
  const allPriorConfirmed = priorReviews.length > 0 && priorReviews.every(review => confirmedPlans.includes(review.plan_id))
  let totalLabel = '请填完整后核对'
  try { totalLabel = `${Number(months.reduce((sum, r) => sum + percentUnits(r.percent), 0n)) / 1000000}%` } catch { /* 未填写时显示说明。 */ }
  useEffect(() => {
    let current = true
    serial.current++; setRows([]); setError(null); setOpen(false); setConfiguration(null); setLoading(true); setMonths([{ percent: '' }]); setReason('')
    setConfirmedPlans([]); setPreparing(false); setBusy(false)
    setOpening(null); setOriginalOpening(null); setOpeningRequired(false); setOpeningLocked(false); setLegacyThrough(undefined)
    loadAnnualPlans(employee, year).then(r => { if (current) setRows(r.items) }, e => { if (current) setError(e) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false; serial.current++ }
  }, [employee, year, reload])
  function close() { serial.current++; setOpen(false); setPreparing(false); setConfiguration(null); setConfirmedPlans([]); setMonths([{ percent: '' }]); setReason(''); setFormError(null); setOpening(null); setOriginalOpening(null) }
  async function start() {
    if (!visible || !access.can() || busy) return
    const request = ++serial.current
    setOpen(true); setPreparing(true); setConfiguration(null); setConfirmedPlans([]); setFormError(null); setMonths([{ percent: '' }]); setReason('')
    setOpening(null); setOriginalOpening(null); setOpeningRequired(false); setOpeningLocked(false)
    try {
      const r = await loadAnnualPlans(employee, year)
      if (alive() && request === serial.current) {
        if (r.amounts_hidden || r.items[0]?.opening_balance === '***') throw annualPlanError('当前不能完整查看年度接续内容，请联系管理员核对显示权限。')
        setRows(r.items); setConfiguration({ employee, year, token: r.configuration_token, priorReviews: r.prior_reviews ?? [] })
        setOpeningRequired(!!r.opening_required); setOpeningLocked(!!r.opening_locked); setLegacyThrough(r.legacy_through)
        const old = r.items[0]?.opening_balance
        const original = old ?? null
        setOriginalOpening(original); setOpening(original ? openingInput(original) : r.opening_required ? { through_period: r.legacy_through ?? `${year - 1}-12`, paid_annual: '', pending_deductions: [] } : null)
      }
    } catch (e) { if (alive() && request === serial.current) setFormError(e) }
    finally { if (alive() && request === serial.current) setPreparing(false) }
  }
  async function save() {
    if (!access.can() || !currentConfiguration || busy || preparing) return
    let ratios: { month: number; ratio: string }[]
    let openingValue: OpeningInput | null
    try {
      if (!reason.trim()) throw annualPlanError('请填写配置说明。')
      if (months.some(r => !r.month) || new Set(months.map(r => r.month)).size !== months.length) throw annualPlanError('请选择不重复的发放月份。')
      const units = months.map(r => percentUnits(r.percent))
      if (units.reduce((s, n) => s + n, 0n) !== 100000000n) throw annualPlanError('各月分配比例合计须为100%。')
      ratios = months.map((r, i) => ({ month: r.month!, ratio: ratioValue(units[i]) }))
      const normalized = checkedOpening(opening)
      openingValue = normalized && originalOpening && JSON.stringify(normalized) === JSON.stringify(openingInput(originalOpening)) ? originalOpening : normalized
    } catch (e) { setFormError(e); return }
    const request = serial.current
    setBusy(true); setFormError(null)
    try {
      await api.post(`/v1/hr/employees/${employee}/annual-payment-plans?year=${year}`, {
        expected_configuration_token: currentConfiguration.token, month_ratios: ratios, reason: reason.trim(), opening_balance: openingValue,
        ...(allPriorConfirmed ? { prior_review_tokens: priorReviews.map(review => review.review_token) } : {}),
      })
      if (alive() && request === serial.current) { message.success('年度计划已保存，旧记录保留。后续试算将核对计划，已锁定工资不改。'); close(); setReload(n => n + 1) }
    } catch (e) { if (alive() && request === serial.current) { setConfiguration(null); setConfirmedPlans([]); setFormError(e) } }
    finally { if (alive() && request === serial.current) setBusy(false) }
  }
  return <Card title="年度集中发放计划">
    <Alert type="warning" showIcon message="在对应月份试算工资时按计划自动计入。请先配置工资方案中的年度发放和待扣款项目。保存计划不会直接锁定或发放工资；按比例月发者，这里的100%指月发后的余额。" />
    <Space style={{ margin: '12px 0' }} wrap>
      <span>发放年份</span><InputNumber aria-label="发放年份" value={year} min={1900} max={9998} precision={0} disabled={busy || preparing}
        onChange={value => { if (value !== null && Number.isInteger(value) && value >= 1900 && value <= 9998) setYear(value) }} />
      <Button disabled={loading || busy || preparing} onClick={() => setReload(n => n + 1)}>重新读取年度计划</Button>
      <RoleButton disabled={loading || !!error || busy || preparing} onClick={() => void start()}>另存年度计划</RoleButton>
    </Space>
    {!visible && <Alert type="info" message="当前角色的发放比例和配置说明已隐藏。" />}
    {error ? <ErrorState error={error} onRetry={() => setReload(n => n + 1)} /> : <Table rowKey="id" loading={loading} dataSource={rows} pagination={{ pageSize: 10 }}
      locale={{ emptyText: '该员工本年尚无发放计划' }} columns={[
        { title: '保存序号', dataIndex: 'version' },
        { title: '月份及分配比例', render: (_, r) => !visible || !Array.isArray(r.month_ratios) ? '***' : r.month_ratios.map(m => `${m.month}月：${Number(m.ratio) * 100}%`).join('；') },
        { title: '配置说明', render: (_, r) => visible ? r.reason : '***' },
        { title: '原薪资依据', render: (_, r) => <Space direction="vertical" size={0}>
          <span>{r.salary_source_changed ? '薪资档案已变化，请重新核对计划' : '与当前档案一致'}</span>
          {visible && r.prior_confirmed === true && <span>已复核原计划</span>}
        </Space> },
        { title: '旧工资接续', render: (_, r) => !visible ? '***' : r.opening_balance && r.opening_balance !== '***' ? `${r.opening_balance.through_period}：已发年度款${r.opening_balance.paid_annual}元` : '未设置' },
      ]} expandable={{ expandedRowRender: row => {
        const value = row.opening_balance
        if (!visible || value === '***') return <Alert type="info" message="接续金额和待扣款明细已隐藏。" />
        if (!value) return <span>这份计划未设置旧工资接续。</span>
        const kinds: Record<string, string> = { attendance: '考勤待扣款', social_insurance: '个人社保垫付', housing_fund: '个人公积金垫付' }
        return <Space direction="vertical" style={{ width: '100%' }}>
          <span>接续到{value.through_period}，已发年度款{value.paid_annual}元。</span>
          <Table size="small" rowKey="key" pagination={false} dataSource={value.pending_deductions.map((r, key) => ({ ...r, key }))}
            locale={{ emptyText: '已核对的接续记录没有待扣款' }} columns={[
              { title: '原月份', dataIndex: 'period' }, { title: '待扣项目', render: (_, r) => kinds[r.category] ?? '待核对' },
              { title: '待扣金额（元）', dataIndex: 'amount' }, { title: '原说明', dataIndex: 'label' },
            ]} />
        </Space>
      } }} />}
    <RoleModal title="另存年度发放计划" width={880} open={visible && open} onCancel={close} onOk={() => void save()} okText="保存新计划" confirmLoading={busy}
      okButtonProps={{ disabled: !currentConfiguration || preparing || busy }} cancelButtonProps={{ disabled: busy }} maskClosable={!busy} closable={!busy} destroyOnClose>
      <p>请为{year}年选择1至12个不重复月份，各月比例合计100%。原计划和已锁定工资保留。</p>
      {preparing ? <p>正在重新读取年度计划，请稍候…</p> : <Space direction="vertical" style={{ width: '100%' }}>
        {months.map((r, i) => <Space key={i}>
          <Select aria-label={`第${i + 1}个发放月份`} placeholder="发放月份" style={{ width: 110 }} disabled={busy} value={r.month}
            options={Array.from({ length: 12 }, (_, n) => ({ value: n + 1, label: `${n + 1}月` }))}
            onChange={month => setMonths(items => items.map((v, n) => n === i ? { ...v, month } : v))} />
          <InputNumber<string> aria-label={`第${i + 1}个分配比例`} placeholder="比例（%）" stringMode min="0.000001" max="100" precision={6} disabled={busy} value={r.percent}
            onChange={percent => setMonths(items => items.map((v, n) => n === i ? { ...v, percent: percent ?? '' } : v))} />
          <Button disabled={months.length <= 1 || busy} onClick={() => setMonths(items => items.filter((_, n) => i !== n))}>移除此月</Button>
        </Space>)}
        <Button disabled={months.length >= 12 || busy} onClick={() => setMonths(items => [...items, { percent: '' }])}>增加发放月份</Button>
        <span>分配比例合计：{totalLabel}</span>
        <Input.TextArea aria-label="年度计划配置说明" placeholder="配置说明" maxLength={500} rows={2} disabled={busy} value={reason} onChange={e => setReason(e.target.value)} />
        {priorReviews.length > 0 && <Card size="small" title="复核原任期发放计划">
          <Space direction="vertical" style={{ width: '100%' }}>
            <Alert type="info" showIcon message={allPriorConfirmed
              ? '保存时将一并确认下列原计划。'
              : '可先保存新计划。原计划未全部确认时，暂停合并试算。'} />
            {priorReviews.map(review => <Space key={review.plan_id} direction="vertical" size={2}>
              <span>任期 {review.start} 至 {review.end}，原计划第{review.version}版</span>
              <span>重核后原任期全年集中应发 {review.concentrated_total} 元</span>
              <Checkbox disabled={busy} checked={confirmedPlans.includes(review.plan_id)} onChange={event => {
                const checked = event.target.checked
                setConfirmedPlans(ids => checked ? [...ids, review.plan_id] : ids.filter(id => id !== review.plan_id))
              }}>确认沿用原计划第{review.version}版的发放月份及比例，按原任期已生效的调薪核算原工资</Checkbox>
            </Space>)}
          </Space>
        </Card>}
        <AnnualOpeningEditor value={opening} onChange={setOpening} year={year} legacyThrough={legacyThrough} required={openingRequired} locked={openingLocked} busy={busy} />
      </Space>}
      {!!formError && <Alert type="error" showIcon message="年度发放计划尚未保存"
        description={formError instanceof ApiError ? formError.message : '请关闭本窗口后重新打开，再核对并保存；仍未完成时请联系管理员。'} />}
    </RoleModal>
  </Card>
}
