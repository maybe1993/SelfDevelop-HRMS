import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Spin, Table, Typography } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import {
  PAYROLL_REOPEN, payrollReopenApi, type PayrollReopenAmounts, type PayrollReopenTarget, type PayrollReopenTrial,
  type PayrollReopenTrialKey, type SavedPayrollReopenTrial,
} from '../api/payroll-reopen'
import { useCurrentPage } from '../utils/use-current-page'
import { newRequestId } from '../utils/request-id'
import { useRoleAccess } from './RoleAccess'

type Draft = { revisionId: number | null; text: string; requestKey?: string }
type TrialSaveAttempt = { candidate: PayrollReopenTrial; requestKey: string }
type Props = { taskId: number; employeeId: number; detailId: number; period: string; title: string; close: () => void }

const noTarget = '没有找到可办理的原锁定工资。请核对工资明细和办理权限。'
const readAgain = '重新读取办理进度'
const newerSavedTrial = '本次修订草稿已保存，随后又保存了另一份草稿。页面显示最新草稿。'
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
  const evidence = result.original_evidence
  return <section aria-label="新版工资试算结果">
    <Typography.Title level={5}>新版工资试算结果</Typography.Title>
    <Alert type="info" showIcon
      message={result.saved_trial ? '修订草稿已保存，仍待重新锁定。' : '本次试算仅供核对，未保存、未发放。'}
      description="实际付款和原工资调整由薪资专员另行核对。" />
    {result.saved_trial && <p>保存人　{result.saved_trial.operator} · {time.format(new Date(result.saved_trial.created_at))}</p>}
    <Table size="small" pagination={false} dataSource={amounts} columns={[
      { title: '工资金额', dataIndex: 'label' },
      { title: '原工资（元）', dataIndex: 'original', align: 'right' },
      { title: '新版工资（元）', dataIndex: 'proposed', align: 'right' },
    ]} />
    <p><strong>两版工资的实发差额</strong>　{result.net_difference} 元</p>
    {evidence && <section aria-label="原工资办理记录">
      <Typography.Title level={5}>原工资办理记录</Typography.Title>
      <Space size={[16, 4]} wrap>
        <span>原工资调整：{evidence.adjustment_count} 笔</span>
        <span>工资条：{evidence.payslip_issued ? '已发放' : '未发放'}，{evidence.payslip_acknowledged ? '员工已确认' : '员工未确认'}</span>
        {evidence.bank_export_count !== null && <span>银行代发导出：{evidence.bank_export_count} 次</span>}
        <span>实际付款：待核对</span>
      </Space>
    </section>}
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
  const [savingTrial, setSavingTrial] = useState(false)
  const [trialSaveUnconfirmed, setTrialSaveUnconfirmed] = useState(false)
  const [savedTrialReadFailed, setSavedTrialReadFailed] = useState(false)
  const pendingTrialSave = useRef<TrialSaveAttempt | null>(null)
  const lastSavedTrial = useRef<SavedPayrollReopenTrial | null>(null)
  const [trialNotice, setTrialNotice] = useState('')
  const [trialResult, setTrialResult] = useState<PayrollReopenTrial | null>(null)
  const trialVersion = useRef(0)
  const [target, setTarget] = useState<PayrollReopenTarget | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [unknownResult, setUnknownResult] = useState(false)
  const [error, setError] = useState('')
  const active = target?.revisions.find(row => row.status === 'pending_review')
  const canSubmit = !!active || target?.can_register === true
  const hasTrialAccess = access.canView('payroll:view_amount', 'payroll') && access.can('payroll:read')
    && access.can(PAYROLL_REOPEN) && access.can('payroll:calculate')
  const canTrial = !!active && target?.status === 'eligible' && hasTrialAccess
  const trialKey = useCallback((revisionId: number): PayrollReopenTrialKey => ({
    taskId, employeeId, detailId, revisionId, period,
  }), [taskId, employeeId, detailId, period])
  const actionBusy = saving || savingTrial || trialLoading
  const revisionId = active?.id ?? null
  const currentDraft = draft?.revisionId === revisionId ? draft : null

  useEffect(() => {
    if (!canTrial) {
      trialVersion.current++
      setTrialResult(null)
    }
  }, [canTrial])

  useEffect(() => {
    if (hasTrialAccess) return
    pendingTrialSave.current = null
    lastSavedTrial.current = null
    setTrialSaveUnconfirmed(false)
    setSavedTrialReadFailed(false)
  }, [hasTrialAccess])

  const read = useCallback(async () => {
    if (busy.current || !alive()) return
    busy.current = true
    setTarget(null)
    setTrialResult(null)
    lastSavedTrial.current = null
    setError('')
    setTrialNotice('')
    setSavedTrialReadFailed(false)
    setLoading(true)
    let viewedTarget: PayrollReopenTarget | null = null
    try {
      viewedTarget = await payrollReopenApi.preview(taskId, employeeId, detailId)
      if (!alive()) return
      if (!viewedTarget) {
        pendingTrialSave.current = null
        setTrialSaveUnconfirmed(false)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
        return
      }
      const revision = hasTrialAccess && viewedTarget.status === 'eligible'
        && viewedTarget.revisions.find(row => row.status === 'pending_review')
      if (revision) {
        const key = trialKey(revision.id)
        const pending = pendingTrialSave.current
        const attempted = pending?.candidate.revision_id === revision.id ? pending : null
        const receipt = attempted ? await payrollReopenApi.readSavedTrial(key, attempted.requestKey) : null
        if (!alive()) return
        const latest = await payrollReopenApi.readSavedTrial(key)
        if (!alive()) return
        if (attempted) {
          if (receipt) {
            if (receipt.calculation_ref !== attempted.candidate.calculation_ref) {
              throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '本次保存的试算凭据未能核对。' })
            }
            const superseded = latest && latest.saved_trial.id > receipt.saved_trial.id
            lastSavedTrial.current = superseded ? latest : receipt
            setTrialResult(lastSavedTrial.current)
            pendingTrialSave.current = null
            if (superseded) setTrialNotice(newerSavedTrial)
          } else {
            lastSavedTrial.current = latest
            setTrialResult(attempted.candidate)
            setTrialNotice('未读到本次保存的回执。请核对原试算后，再决定是否重试保存。')
          }
        } else {
          lastSavedTrial.current = latest
          setTrialResult(latest)
          pendingTrialSave.current = null
        }
      } else {
        pendingTrialSave.current = null
      }
      setTrialSaveUnconfirmed(false)
      setTarget(viewedTarget)
    } catch (e) {
      if (!alive()) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        pendingTrialSave.current = null
        setTrialSaveUnconfirmed(false)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else if (viewedTarget && e instanceof ApiError && e.status === 409) {
        pendingTrialSave.current = null
        setTrialSaveUnconfirmed(false)
        setTarget(viewedTarget)
        setError(e.message)
      } else if (viewedTarget) {
        setTarget(viewedTarget)
        setSavedTrialReadFailed(true)
        setError('暂时无法读取已保存的修订草稿，请重新读取办理进度。')
      } else {
        setError('暂时无法读取工资重开进度，请重试。')
      }
    } finally {
      busy.current = false
      if (alive()) setLoading(false)
    }
  }, [alive, taskId, employeeId, detailId, hasTrialAccess, trialKey])

  useEffect(() => { void read() }, [read])

  async function trial() {
    if (busy.current || !alive() || !canTrial || !active || savedTrialReadFailed || trialSaveUnconfirmed) return
    const version = ++trialVersion.current
    busy.current = true
    setTrialLoading(true)
    pendingTrialSave.current = null
    setTrialNotice('')
    setTrialResult(null)
    setError('')
    try {
      const result = await payrollReopenApi.trial(trialKey(active.id))
      if (!alive() || trialVersion.current !== version) return
      const saved = lastSavedTrial.current
      setTrialResult(saved?.revision_id === active.id && saved.calculation_ref === result.calculation_ref
        ? { ...saved, original_evidence: result.original_evidence } : result)
    } catch (e) {
      if (!alive() || trialVersion.current !== version) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        lastSavedTrial.current = null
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

  async function saveTrial() {
    if (busy.current || !alive() || !canTrial || !active || !trialResult || trialResult.saved_trial
      || trialResult.revision_id !== active.id || trialResult.period !== period || trialSaveUnconfirmed || savedTrialReadFailed) return
    const pending = pendingTrialSave.current
    const attempt = pending?.candidate === trialResult ? pending : { candidate: trialResult, requestKey: newRequestId() }
    const key = trialKey(active.id)
    const version = ++trialVersion.current
    busy.current = true
    setSavingTrial(true)
    setError('')
    setTrialNotice('')
    try {
      const receipt = await payrollReopenApi.saveTrial(key, attempt.candidate.calculation_ref, attempt.requestKey)
      if (!alive() || trialVersion.current !== version) return
      let latest: SavedPayrollReopenTrial | null = null
      try {
        latest = await payrollReopenApi.readSavedTrial(key)
      } catch (e) {
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) throw e
        if (!alive() || trialVersion.current !== version) return
        setTrialNotice('本次修订草稿已保存，暂时无法核对最新草稿。请重新读取办理进度。')
      }
      if (!alive() || trialVersion.current !== version) return
      const superseded = latest && latest.saved_trial.id > receipt.saved_trial.id
      lastSavedTrial.current = superseded ? latest : receipt
      setTrialResult(lastSavedTrial.current)
      pendingTrialSave.current = null
      if (superseded) setTrialNotice(newerSavedTrial)
    } catch (e) {
      if (!alive() || trialVersion.current !== version) return
      setTrialResult(null)
      lastSavedTrial.current = null
      pendingTrialSave.current = null
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        setTarget(null)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else if (!(e instanceof ApiError) || isWriteResultUnconfirmed(e)) {
        pendingTrialSave.current = attempt
        setTrialSaveUnconfirmed(true)
        setError('暂时无法确认修订草稿是否保存。请先重新读取办理进度。')
      } else if (e.status === 409) {
        setError(e.code === 'PAYROLL_REOPEN_TRIAL_CHANGED'
          ? '工资依据已变化，请重新试算并核对结果后再保存。'
          : `${e.message} 请重新试算并核对结果后再保存。`)
      } else {
        setError('修订草稿未能保存。请重新试算并核对结果后再保存。')
      }
    } finally {
      busy.current = false
      if (alive()) setSavingTrial(false)
    }
  }

  async function save() {
    if (busy.current || !alive() || !canSubmit || !currentDraft?.text.trim()) return
    const attempt = { ...currentDraft, requestKey: currentDraft.requestKey ?? newRequestId() }
    const reason = attempt.text.trim()
    busy.current = true
    setSaving(true)
    setTrialNotice('')
    pendingTrialSave.current = null
    lastSavedTrial.current = null
    setTrialSaveUnconfirmed(false)
    setSavedTrialReadFailed(false)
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

  const shownTrial = canTrial && trialResult?.revision_id === active?.id && trialResult?.period === period ? trialResult : null

  return <Modal title={title} open footer={null} width={640} onCancel={() => { if (!saving && !savingTrial) close() }}
    closable={!saving && !savingTrial} maskClosable={false} keyboard={!saving && !savingTrial}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type="info" message="本页办理工资重开登记。已登记表示待核对，工资仍以原锁定明细为准。" />
      {loading && <Spin aria-label="正在读取办理进度" />}
      {error && <Alert type="error" message={error} showIcon />}
      {canTrial && trialNotice && <Alert type="info" message={trialNotice} showIcon />}
      {!loading && (!target || trialSaveUnconfirmed || savedTrialReadFailed || shownTrial) && <Space>
        <Button disabled={actionBusy} onClick={() => void read()}>{readAgain}</Button>
      </Space>}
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
        <Button loading={trialLoading} disabled={actionBusy || trialSaveUnconfirmed || savedTrialReadFailed}
          onClick={() => void trial()}>试算新版工资</Button>
      </Space>}
      {shownTrial && <>
        <TrialAmounts result={shownTrial} />
        {!shownTrial.saved_trial && <Button type="primary" loading={savingTrial} disabled={actionBusy}
          onClick={() => void saveTrial()}>保存为修订草稿</Button>}
      </>}
      {!loading && (canSubmit || (!target && shownDraft)) && <>
        <Input.TextArea aria-label={reasonLabel} placeholder={`请填写${reasonLabel}（最多 300 字）`}
          maxLength={300} value={shownDraft?.text ?? ''} disabled={actionBusy || !target || !!matchingRetry}
          onChange={e => setDraft({ revisionId, text: e.target.value })} />
        {canSubmit && <Button type="primary" loading={saving} disabled={!currentDraft?.text.trim() || actionBusy}
          onClick={() => void save()}>
          {matchingRetry ? (active ? '重试取消重开登记' : '重试登记重开') : (active ? '取消重开登记' : '登记重开')}
        </Button>}
      </>}
    </Space>
  </Modal>
}
