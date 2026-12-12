import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Spin, Table, Typography } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import {
  PAYROLL_REOPEN, payrollReopenApi, type PayrollReopenAmounts, type PayrollReopenTarget, type PayrollReopenTrial,
} from '../api/payroll-reopen'
import { useCurrentPage } from '../utils/use-current-page'
import { newRequestId } from '../utils/request-id'
import { useRoleAccess } from './RoleAccess'

type Draft = { revisionId: number | null; text: string; requestKey?: string }
type Props = { taskId: number; employeeId: number; detailId: number; period: string; title: string; close: () => void }

const noTarget = '没有找到可办理的原锁定工资。请核对工资明细和办理权限。'
const readAgain = '重新读取办理进度'
const blockedText: Record<Exclude<PayrollReopenTarget['status'], 'eligible'>, string> = {
  next_month_started: '该员工下月工资已经试算，本期不能重开。',
  period_needs_review: '原工资月份需要核对，本期暂不能重开。',
}
const rejectionText: Record<string, string> = {
  PAYROLL_REOPEN_NEXT_MONTH_STARTED: blockedText.next_month_started,
  PAYROLL_REOPEN_PERIOD_NEEDS_REVIEW: blockedText.period_needs_review,
  PAYROLL_REOPEN_ALREADY_REGISTERED: '原工资已有待核对的重开记录，请重新读取办理进度。',
  PAYROLL_REOPEN_CANCEL_CHANGED: '这条工资重开记录已有变化，请重新读取办理进度。',
}
const time = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})

const amountLabels: Record<keyof PayrollReopenAmounts, string> = {
  gross_pay: '应发', tax: '个税', net_pay: '实发', si_employee: '个人社保', hf_employee: '个人公积金',
}
const itemLabels = { income: '收入', deduction: '扣款', statistical: '仅统计', tax: '计税' }

function TrialAmounts({ result }: { result: PayrollReopenTrial }) {
  const amounts = (Object.keys(amountLabels) as (keyof PayrollReopenAmounts)[]).map(key => ({
    key, label: amountLabels[key], original: result.original[key], proposed: result.proposed[key],
  }))
  return <section aria-label="新版工资试算结果">
    <Typography.Title level={5}>新版工资试算结果</Typography.Title>
    <Alert type="info" showIcon message="本次试算仅供核对，未保存、未发放。"
      description="已付款和调整记录由薪资专员另行核对。" />
    <Table size="small" pagination={false} dataSource={amounts} columns={[
      { title: '工资金额', dataIndex: 'label' },
      { title: '原工资（元）', dataIndex: 'original', align: 'right' },
      { title: '新版工资（元）', dataIndex: 'proposed', align: 'right' },
    ]} />
    <p><strong>两版工资的实发差额</strong>　{result.net_difference} 元</p>
    {result.later_tax_review_required && <Alert type="warning" showIcon message="后续月份的个税也需要核对。" />}
    <Typography.Title level={5}>新版工资项目</Typography.Title>
    <Table size="small" pagination={result.items.length > 10 ? { pageSize: 10, showSizeChanger: false } : false}
      dataSource={result.items.map((item, key) => ({ ...item, key }))} columns={[
        { title: '工资项目', dataIndex: 'name' },
        { title: '项目性质', render: (_, item) => itemLabels[item.item_type] },
        { title: '金额（元）', dataIndex: 'amount', align: 'right' },
      ]} />
  </section>
}

export function PayrollReopenReview({ taskId, employeeId, detailId, period, title, close }: Props) {
  const access = useRoleAccess()
  const alive = useCurrentPage()
  const busy = useRef(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [trialLoading, setTrialLoading] = useState(false)
  const [trialResult, setTrialResult] = useState<PayrollReopenTrial | null>(null)
  const trialVersion = useRef(0)
  const [target, setTarget] = useState<PayrollReopenTarget | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [unknownResult, setUnknownResult] = useState(false)
  const [error, setError] = useState('')
  const active = target?.revisions.find(row => row.status === 'pending_review')
  const canSubmit = !!active || target?.can_register === true
  const canTrial = !!active && target?.status === 'eligible' && access.canView('payroll:view_amount', 'payroll')
    && access.can('payroll:read') && access.can(PAYROLL_REOPEN) && access.can('payroll:calculate')
  const revisionId = active?.id ?? null
  const currentDraft = draft?.revisionId === revisionId ? draft : null

  useEffect(() => {
    if (!canTrial) {
      trialVersion.current++
      setTrialResult(null)
    }
  }, [canTrial])

  const read = useCallback(async () => {
    if (busy.current || !alive()) return
    busy.current = true
    setTarget(null)
    setTrialResult(null)
    setError('')
    setLoading(true)
    try {
      const result = await payrollReopenApi.preview(taskId, employeeId, detailId)
      if (!alive()) return
      if (result) {
        setTarget(result)
      } else {
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      }
    } catch (e) {
      if (!alive()) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else {
        setError('暂时无法读取工资重开进度，请重试。')
      }
    } finally {
      busy.current = false
      if (alive()) setLoading(false)
    }
  }, [alive, taskId, employeeId, detailId])

  useEffect(() => { void read() }, [read])

  async function trial() {
    if (busy.current || !alive() || !canTrial || !active) return
    const version = ++trialVersion.current
    busy.current = true
    setTrialLoading(true)
    setTrialResult(null)
    setError('')
    try {
      const result = await payrollReopenApi.trial(taskId, employeeId, detailId, active.id, period)
      if (alive() && trialVersion.current === version) setTrialResult(result)
    } catch (e) {
      if (!alive() || trialVersion.current !== version) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        setTarget(null)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else if (e instanceof ApiError && (e.status === 409 || e.code === 'INCOMPLETE_RESPONSE')) {
        setTarget(null)
        setError(e.code === 'INCOMPLETE_RESPONSE' ? '未收到可核对的完整试算结果，请重新读取办理进度。' : e.message)
      } else {
        setError('暂时无法取得新版工资试算，请重试。')
      }
    } finally {
      busy.current = false
      if (alive()) setTrialLoading(false)
    }
  }

  async function save() {
    if (busy.current || !alive() || !canSubmit || !currentDraft?.text.trim()) return
    const attempt = { ...currentDraft, requestKey: currentDraft.requestKey ?? newRequestId() }
    const reason = attempt.text.trim()
    busy.current = true
    setSaving(true)
    setTrialResult(null)
    setError('')
    try {
      if (attempt.revisionId === null) {
        await payrollReopenApi.register(taskId, employeeId, detailId, reason, attempt.requestKey)
      } else {
        await payrollReopenApi.cancel(taskId, employeeId, detailId, attempt.revisionId, reason)
      }
      if (!alive()) return
      setDraft(null)
      setUnknownResult(false)
    } catch (e) {
      if (!alive()) return
      setTarget(null)
      if (!(e instanceof ApiError) || isWriteResultUnconfirmed(e)) {
        setDraft(attempt)
        setUnknownResult(true)
        setError('暂时无法确认办理结果。请先重新读取办理进度，再决定是否重试。')
      } else {
        const unavailable = [401, 403, 404].includes(e.status)
        setDraft(unavailable ? null : { revisionId: attempt.revisionId, text: attempt.text })
        setUnknownResult(false)
        setError(unavailable ? noTarget : rejectionText[e.code] ?? '本次未能办理，请重新读取办理进度。')
      }
      return
    } finally {
      busy.current = false
      if (alive()) setSaving(false)
    }
    await read()
  }

  const matchingRetry = unknownResult && currentDraft?.requestKey
  const shownDraft = target ? currentDraft : draft
  const reasonLabel = (target ? revisionId : shownDraft?.revisionId) != null ? '取消原因' : '重开原因'

  return <Modal title={title} open footer={null} width={640} onCancel={() => { if (!saving) close() }}
    closable={!saving} maskClosable={false} keyboard={!saving}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type="info" message="本页办理工资重开登记。已登记表示待核对，工资仍以原锁定明细为准。" />
      {loading && <Spin aria-label="正在读取办理进度" />}
      {error && <Alert type="error" message={error} showIcon />}
      {!loading && !target && <Button onClick={() => void read()}>{readAgain}</Button>}
      {target?.status && target.status !== 'eligible' && <Alert type="warning" message={blockedText[target.status]} showIcon />}
      {target?.revisions.map(row => <section key={row.id} aria-label={row.status === 'pending_review' ? '待核对的重开记录' : '已取消的重开记录'}>
        <strong>{row.status === 'pending_review' ? '已登记，待核对' : '已取消'}</strong>
        <div>操作人（登记）　{row.operator} · {time.format(new Date(row.created_at))}</div>
        <div>重开原因　{row.reason}</div>
        {row.status === 'cancelled' && row.cancelled_at && <>
          <div>操作人（取消）　{row.cancelled_by} · {time.format(new Date(row.cancelled_at))}</div>
          <div>取消原因　{row.cancel_reason}</div>
        </>}
      </section>)}
      {canTrial && <Space>
        <Button loading={trialLoading} disabled={saving || trialLoading} onClick={() => void trial()}>试算新版工资</Button>
        {trialResult && <Button onClick={() => void read()}>{readAgain}</Button>}
      </Space>}
      {canTrial && trialResult && trialResult.revision_id === active?.id && trialResult.period === period
        && <TrialAmounts result={trialResult} />}
      {!loading && (canSubmit || (!target && shownDraft)) && <>
        <Input.TextArea aria-label={reasonLabel} placeholder={`请填写${reasonLabel}（最多 300 字）`}
          maxLength={300} value={shownDraft?.text ?? ''} disabled={saving || trialLoading || !target || !!matchingRetry}
          onChange={e => setDraft({ revisionId, text: e.target.value })} />
        {canSubmit && <Button type="primary" loading={saving} disabled={!currentDraft?.text.trim() || saving || trialLoading}
          onClick={() => void save()}>
          {matchingRetry ? (active ? '重试取消重开登记' : '重试登记重开') : (active ? '取消重开登记' : '登记重开')}
        </Button>}
      </>}
    </Space>
  </Modal>
}
