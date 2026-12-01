import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Input, InputNumber, Radio, Space, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import { ApiError } from '../api/client'
import { loadNativeSources, sourceMoney, sourceMonth, type NativeWage } from '../api/annual-opening-sources'
import { checkedReviewWages, loadOpeningReviews, reviewError, reviewDisplayTime, saveOpeningReview,
  type OpeningReview, type OpeningReviewCreate, type OpeningReviewState } from '../api/annual-opening-reviews'
import { OriginalItems } from './AnnualNativeSources'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

type Draft = { choice?: 'annual' | 'none'; reason: string; reference: string }
type Preparation = { state: OpeningReviewState; wages: NativeWage[] }
const labels: Record<OpeningReview['status'], string> = { SAVED: '已保存', CURRENT: '与原工资一致', NEEDS_REVIEW: '待重新核对', OTHER_OPENING: '以前的接续资料', PENDING_EXTERNAL_DOCUMENTS: '待补外部原件' }

export default function AnnualOpeningReviews({ employee }: { employee: number }) {
  const access = useRoleAccess(), alive = useCurrentPage(), { message } = App.useApp()
  const allowed = access.can('payroll:read') && access.canView('payroll:view_amount', 'payroll')
  const canWrite = allowed && access.can('salary:write')
  const currentAccess = useRef({ allowed, canWrite }); currentAccess.current = { allowed, canWrite }
  const [year, setYear] = useState(dayjs().year()), [page, setPage] = useState(1), [reload, setReload] = useState(0)
  const [data, setData] = useState<OpeningReviewState>(), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false)
  const [preparation, setPreparation] = useState<Preparation>(), [drafts, setDrafts] = useState<Record<number, Draft>>({})
  const [reason, setReason] = useState(''), [formError, setFormError] = useState<unknown>(null), [uncertain, setUncertain] = useState(false)
  const historySerial = useRef(0), serial = useRef(0), requestKey = useRef(''), retryBody = useRef<OpeningReviewCreate | null>(null)
  function clear() { setPreparation(undefined); setDrafts({}); setReason(''); setFormError(null); setUncertain(false); retryBody.current = null; requestKey.current = '' }
  function close() { serial.current++; setOpen(false); setPreparing(false); clear() }
  useEffect(() => {
    const request = ++historySerial.current
    setData(undefined); setError(null); setLoading(allowed)
    if (allowed) loadOpeningReviews(employee, year, page).then(value => { if (alive() && request === historySerial.current) setData(value) }, e => { if (alive() && request === historySerial.current) setError(e) })
      .finally(() => { if (alive() && request === historySerial.current) setLoading(false) })
    return () => { historySerial.current++ }
  }, [employee, year, page, reload, allowed, alive])
  useEffect(() => { close(); setPage(1); return () => { serial.current++ } }, [employee, year, allowed, canWrite])
  async function start() {
    if (!alive() || !currentAccess.current.canWrite || busy) return
    const request = ++serial.current
    clear(); setOpen(true); setPreparing(true)
    requestKey.current = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
    try {
      const state = await loadOpeningReviews(employee, year)
      if (!alive() || request !== serial.current || !currentAccess.current.canWrite) return
      if (!state.can_save) throw reviewError(state.message)
      const native = await loadNativeSources(employee, year)
      if (!alive() || request !== serial.current || !currentAccess.current.canWrite) return
      const wages = checkedReviewWages(state, native)
      setPreparation({ state, wages })
      setDrafts(Object.fromEntries(wages.filter(w => w.can_select_for_opening).map(w => [w.detail_id, { reason: '', reference: '' }])))
    } catch (e) { if (alive() && request === serial.current) setFormError(e) }
    finally { if (alive() && request === serial.current) setPreparing(false) }
  }
  function change(id: number, values: Partial<Draft>) { setDrafts(previous => ({ ...previous, [id]: { ...previous[id], ...values } })) }
  async function save() {
    if (!alive() || !currentAccess.current.canWrite || !preparation || busy || preparing) return
    const request = serial.current
    let body = retryBody.current
    if (!body) {
      try {
        const state = preparation.state
        if (!state.can_save || !state.plan_id || !state.plan_digest || !state.configuration_token || !state.native_read_revision) throw reviewError()
        if (!reason.trim() || reason.trim() === '***') throw reviewError('请填写本次另存说明。')
        const confirmations = preparation.wages.filter(w => w.can_select_for_opening).map(w => {
          const draft = drafts[w.detail_id]
          if (!draft?.choice) throw reviewError(`请先确认工资单${w.detail_id}有无年度款。`)
          if (!draft.reason.trim() || !draft.reference.trim() || draft.reason.trim() === '***' || draft.reference.trim() === '***') throw reviewError(`请补齐工资单${w.detail_id}的核对说明和依据。`)
          if (draft.choice === 'none' && !w.can_confirm_no_annual_income) throw reviewError('本单不能确认为无年度款，请重新读取原项目后核对。')
          const items = draft.choice === 'annual' ? [...(w.annual_item_candidate_ids ?? [])] : []
          if (draft.choice === 'annual' && !items.length) throw reviewError('本单没有可直接确认的年度款项目，请先补齐原细项。')
          return { detail_id: w.detail_id, expected_snapshot_digest: w.native_snapshot_digest, item_ids: items,
            no_annual_income: draft.choice === 'none', reason: draft.reason.trim(), reference: draft.reference.trim() }
        })
        body = { plan_id: state.plan_id, plan_digest: state.plan_digest, expected_configuration_token: state.configuration_token,
          native_read_revision: state.native_read_revision, expected_previous_digest: state.expected_previous_digest,
          confirmations, request_key: requestKey.current, reason: reason.trim() }
        retryBody.current = body
      } catch (e) { setFormError(e); return }
    }
    setBusy(true); setFormError(null)
    try {
      const saved = await saveOpeningReview(employee, year, body)
      if (!alive() || request !== serial.current || !currentAccess.current.canWrite) return
      message.success(saved.idempotent ? '已回读上次保存的记录，没有重复另存。请在历史中核对当前状态。' : '核对已保存，原工资和计划保留；没有计算或发放工资。')
      close(); setPage(1); setReload(n => n + 1)
    } catch (e) {
      if (!alive() || request !== serial.current) return
      const retryable = e instanceof ApiError && (e.status === 0 || e.status >= 500 || e.code === 'ANNUAL_OPENING_RESPONSE_INCOMPLETE')
      setFormError(e)
      if (retryable) setUncertain(true)
      else { setPreparation(undefined); setDrafts({}); retryBody.current = null; setUncertain(false) }
    } finally { if (alive()) setBusy(false) }
  }
  if (!allowed) return <Alert type="info" showIcon message="当前账号不能查看工资金额，无法读取逐月核对。请联系管理员核对显示权限。" />
  const current = data?.employee_id === employee && data.year === year ? data : undefined
  const locked = busy || uncertain
  return <Card title="旧年度款逐月核对">
    <Alert type="info" showIcon message="先查看原工资，再逐单确认并另存核对。原工资和原计划保留，不会因此计算或发放工资。"
      description="本次只办理本系统原工资；发现外部资料时仍须补齐可取用的原件，不能用文件摘要代替。" />
    <Space wrap style={{ margin: '12px 0' }}>
      <span>核对年份</span><InputNumber aria-label="逐月核对年份" value={year} min={1900} max={9998} precision={0} disabled={open || busy}
        onChange={value => { if (value !== null && Number.isInteger(value) && value >= 1900 && value <= 9998) { setYear(value); setPage(1) } }} />
      <Button disabled={loading || open || busy} onClick={() => setReload(n => n + 1)}>重新读取核对历史</Button>
      <RoleButton permission="salary:write" disabled={loading || !!error || !current?.can_save || open || busy} onClick={() => void start()}>开始逐单核对</RoleButton>
    </Space>
    {!canWrite && <Alert type="info" message="当前仅可查看核对历史。如需补充，请联系有权限的HR。" />}
    {loading && <p role="status">正在读取核对历史，请稍候…</p>}
    {error != null && <ErrorState error={error} onRetry={() => setReload(n => n + 1)} />}
    {current && <>
      <Alert type={current.status === 'REVIEW_REQUIRED' ? 'info' : 'warning'} showIcon message={current.message} />
      {current.opening && <p>接续至{sourceMonth(current.opening.through_period)}，已发年度款{sourceMoney(current.opening.paid_annual)}元。</p>}
      <Table<OpeningReview> rowKey="id" size="small" dataSource={current.items}
        pagination={{ current: page, pageSize: 10, total: current.total, showSizeChanger: false, onChange: next => { if (!open) setPage(next) } }}
        locale={{ emptyText: '该员工本年还没有保存逐月核对' }} columns={[
          { title: '记录编号', dataIndex: 'id' }, { title: '核对版本', dataIndex: 'version' }, { title: '状态', render: (_, row) => <Tag>{labels[row.status]}</Tag> },
          { title: '保存时间', render: (_, row) => dayjs(reviewDisplayTime(row.created_at)).format('YYYY年M月D日 HH:mm') },
          { title: '另存说明', dataIndex: 'reason' },
        ]} expandable={{ expandedRowRender: row => <Space direction="vertical" style={{ width: '100%' }}>
          <Alert type={row.status === 'CURRENT' || row.status === 'SAVED' ? 'info' : 'warning'} showIcon message={row.message} />
          <Table rowKey="period" size="small" pagination={false} dataSource={row.months} locale={{ emptyText: '这份记录没有逐月原工资，请联系HR核对' }} columns={[
            { title: '原月份', render: (_, month) => sourceMonth(month.period) }, { title: '原年度款（元）', render: (_, month) => sourceMoney(month.amount) },
            { title: '原工资份数', dataIndex: 'wage_count' },
          ]} />
        </Space>, expandIcon: ({ expanded, onExpand, record }) => <Button type="link" aria-label={`${expanded ? '收起' : '查看'}记录${record.id}的核对明细`} onClick={event => onExpand(record, event)}>{expanded ? '收起明细' : '查看明细'}</Button> }} />
    </>}
    <RoleModal permission="salary:write" title="逐单确认并另存核对" width={1000} open={open} onCancel={close} onOk={() => void save()}
      okText={uncertain ? '重试本次提交' : '另存新核对'} confirmLoading={busy} okButtonProps={{ disabled: !preparation || preparing || busy }}
      cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} destroyOnClose>
      {preparing && <p role="status">正在重新读取计划和原工资，请稍候…</p>}
      {!!formError && <Alert type="warning" showIcon message={uncertain ? '暂时无法确认提交结果' : '本次核对尚未保存'}
        description={uncertain ? '请重试本次提交确认原记录，系统使用同一个编号，不会重复另存。也可关闭后查看历史。' : formError instanceof ApiError ? formError.message : '暂时未能完成核对，请重新读取后再试。'}
        action={!preparation && !preparing ? <Button onClick={() => void start()}>重新读取再核对</Button> : undefined} />}
      {preparation && <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <p>请先查看每份原工资的项目、税费和调整，再明确有无年度款。0元年度款项目也须确认，不能当作没有项目。</p>
        {preparation.wages.map(wage => <Card key={wage.detail_id} size="small" title={`${sourceMonth(wage.period)} · 工资单${wage.detail_id}`}>
          <Typography.Text>应发{sourceMoney(wage.gross_pay)}元；原个税{sourceMoney(wage.original_tax.income_tax)}元；个人社保{sourceMoney(wage.original_tax.si_employee)}元；个人公积金{sourceMoney(wage.original_tax.hf_employee)}元；原实发{sourceMoney(wage.net_pay)}元。</Typography.Text>
          <OriginalItems wage={wage} />
          {wage.can_select_for_opening ? <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
            <fieldset aria-label={`工资单${wage.detail_id}有无年度款`} style={{ border: 0, margin: 0, padding: 0 }}><legend>本单有无年度款</legend>
            <Radio.Group name={`opening-wage-${wage.detail_id}`} value={drafts[wage.detail_id]?.choice} disabled={locked}
              onChange={event => change(wage.detail_id, { choice: event.target.value })}>
              <Radio value="annual" disabled={!wage.annual_item_candidate_ids?.length}>确认本单有年度款（含0元项目）</Radio>
              <Radio value="none" disabled={!wage.can_confirm_no_annual_income}>确认本单无年度款</Radio>
            </Radio.Group></fieldset>
            <Input.TextArea aria-label={`工资单${wage.detail_id}核对说明`} rows={2} maxLength={500} disabled={locked} placeholder="核对说明：请说明本单哪些原收入属于年度款，或无年度款的依据"
              value={drafts[wage.detail_id]?.reason ?? ''} onChange={event => change(wage.detail_id, { reason: event.target.value })} />
            <Input aria-label={`工资单${wage.detail_id}核对依据`} maxLength={500} disabled={locked} placeholder="核对依据，如本系统工资单编号或原项目名称"
              value={drafts[wage.detail_id]?.reference ?? ''} onChange={event => change(wage.detail_id, { reference: event.target.value })} />
          </Space> : <Alert type="info" showIcon message="本单仅供查看，不重复计入本次补录。" />}
        </Card>)}
        <Input.TextArea aria-label="本次另存说明" rows={2} maxLength={500} disabled={locked} value={reason} placeholder="本次另存说明"
          onChange={event => setReason(event.target.value)} />
      </Space>}
    </RoleModal>
  </Card>
}
