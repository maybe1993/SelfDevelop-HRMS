import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Spin, Table, Typography } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import {
  PAYROLL_REOPEN, hasCompleteReopenAdjustments, isLockForTrial, matchesReopenAdjustmentChoices, payrollReopenApi,
  type PayrollReopenAdjustmentChoices, type PayrollReopenAdjustmentDecision, type PayrollReopenAmounts, type PayrollReopenLock,
  type PayrollReopenSickLeaveReview, type PayrollReopenTarget, type PayrollReopenTrial,
  type PayrollReopenTrialKey, type SavedPayrollReopenTrial,
} from '../api/payroll-reopen'
import type { SickLeaveDraft } from '../api/sick-leave-pay'
import { useCurrentPage } from '../utils/use-current-page'
import { newRequestId } from '../utils/request-id'
import { useRoleAccess } from './RoleAccess'
import { SickLeavePayrollReview } from './SickLeavePayrollReview'
import { SICK_LEAVE_ASSESS } from './SickLeavePaySettings'
import { PayrollReopenAdjustmentReview } from './PayrollReopenAdjustmentReview'

type Draft = { revisionId: number | null; text: string; requestKey?: string }
type TrialInputs = { candidate: PayrollReopenTrial; sickLeave?: PayrollReopenSickLeaveReview; adjustment?: PayrollReopenAdjustmentChoices }
type TrialSaveAttempt = { candidate: PayrollReopenTrial; requestKey: string; includesSickLeave: boolean; adjustment?: PayrollReopenAdjustmentChoices }
type AdjustmentDraft = { candidate: PayrollReopenTrial; decisions: Partial<Record<number, PayrollReopenAdjustmentDecision>> }
type TrialLockAttempt = {
  key: PayrollReopenTrialKey
  candidate: SavedPayrollReopenTrial
  requestKey: string
  receipt?: PayrollReopenLock
  rejection?: string
}
type Props = {
  taskId: number; employeeId: number; detailId: number; period: string; title: string
  close: () => void
  refreshCurrentDetail?: () => void
}

const noTarget = '没有找到可办理的原锁定工资。请核对工资明细和办理权限。'
const readAgain = '重新读取办理进度'
const newerSavedTrial = '本次修订草稿已保存，随后又保存了另一份草稿。页面显示最新草稿。'
const lockChanged = '工资重开记录或修订草稿已有变化，请重新读取办理进度。'
const lockUnconfirmed = '暂时无法确认工资是否重新锁定。请先重新读取办理进度。'
const lockedMessage = '这名员工的本月工资已重新锁定。'
const paymentReminder = '原工资条保留。薪资专员须另行核对原付款，并单独办理新版工资条的发放和实际付款。'
const sickLeaveNeedsReview = '请先核对本次病假，再试算新版工资。'
const sickLeaveNeedsAssessor = '本次工资需要由有病假核定权限的薪资专员核对后再试算。'
const blockedText: Record<Exclude<PayrollReopenTarget['status'], 'eligible'>, string> = {
  annual_used_later: '后续月份已采用这笔年度工资，请先核对后续发放和余额。',
  next_month_started: '该员工下月工资已经试算，本期不能重开。',
  period_needs_review: '原工资月份需要核对，本期暂不能重开。',
}
const rejectionText: Record<string, string> = {
  PAYROLL_REOPEN_ANNUAL_USED_LATER: blockedText.annual_used_later,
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

function sameSavedTrial(a: SavedPayrollReopenTrial, b: SavedPayrollReopenTrial) {
  return a.revision_id === b.revision_id && a.original_detail_id === b.original_detail_id
    && a.employee_id === b.employee_id && a.period === b.period && a.saved_trial.id === b.saved_trial.id
    && a.calculation_ref === b.calculation_ref && a.original.net_pay === b.original.net_pay
    && a.proposed.net_pay === b.proposed.net_pay && a.net_difference === b.net_difference
    && a.adjustment_review?.reference === b.adjustment_review?.reference
    && a.adjustment_review?.complete === b.adjustment_review?.complete
    && a.adjustment_review?.original_final_net === b.adjustment_review?.original_final_net
    && a.adjustment_review?.proposed_final_net === b.adjustment_review?.proposed_final_net
}

function needsSickLeaveReview(error: unknown) {
  return error instanceof ApiError && (
    error.code === 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED' || error.code === 'PAYROLL_SICK_LEAVE_REVIEW_CHANGED'
  )
}

function TrialAmounts({ result, adjustmentChanged }: { result: PayrollReopenTrial; adjustmentChanged: boolean }) {
  const review = result.adjustment_review
  const hasAdjustments = !!review || !!result.original_evidence?.adjustment_count
  const amounts = (Object.keys(amountLabels) as (keyof PayrollReopenAmounts)[]).map(key => ({
    key: String(key), label: key === 'net_pay' && hasAdjustments ? '实发（调整前）' : amountLabels[key],
    original: result.original[key], proposed: result.proposed[key],
  }))
  if (review) amounts.push({ key: 'final_net', label: '实发（含调整）', original: review.original_final_net,
    proposed: adjustmentChanged ? '待重新试算' : review.proposed_final_net ?? '待核对原调整' })
  const evidence = result.original_evidence
  return <section aria-label="新版工资试算结果">
    <Typography.Title level={5}>新版工资试算结果</Typography.Title>
    <Alert type="info" showIcon
      message={result.saved_trial ? '修订草稿已保存，仍待重新锁定。' : '本次试算仅供核对，未保存、未发放。'}
      description={hasAdjustments ? '薪资专员须另行核对实际付款。' : '实际付款和原工资调整由薪资专员另行核对。'} />
    {result.saved_trial && <p>保存人　{result.saved_trial.operator} · {time.format(new Date(result.saved_trial.created_at))}</p>}
    <Table size="small" pagination={false} dataSource={amounts} columns={[
      { title: '工资金额', dataIndex: 'label' },
      { title: '原工资（元）', dataIndex: 'original', align: 'right' },
      { title: '新版工资（元）', dataIndex: 'proposed', align: 'right' },
    ]} />
    {adjustmentChanged ? <p>实发差额待重新试算。</p> : <p>
      <strong>{hasCompleteReopenAdjustments(result) ? '两版工资的实发差额' : '两版工资调整前的实发差额'}</strong>
      　{result.net_difference} 元
    </p>}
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

export function PayrollReopenReview({ taskId, employeeId, detailId, period, title, close, refreshCurrentDetail }: Props) {
  const access = useRoleAccess()
  const alive = useCurrentPage()
  const busy = useRef(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [trialLoading, setTrialLoading] = useState(false)
  const [savingTrial, setSavingTrial] = useState(false)
  const [trialSaveUnconfirmed, setTrialSaveUnconfirmed] = useState(false)
  const [savedTrialReadFailed, setSavedTrialReadFailed] = useState(false)
  const [lockConfirmation, setLockConfirmation] = useState<SavedPayrollReopenTrial | null>(null)
  const [lockingTrial, setLockingTrial] = useState(false)
  const [lockReadRequired, setLockReadRequired] = useState(false)
  const [lockNotice, setLockNotice] = useState('')
  const pendingTrialLock = useRef<TrialLockAttempt | null>(null)
  const pendingTrialSave = useRef<TrialSaveAttempt | null>(null)
  const lastSavedTrial = useRef<SavedPayrollReopenTrial | null>(null)
  const [trialNotice, setTrialNotice] = useState('')
  const [trialResult, setTrialResult] = useState<PayrollReopenTrial | null>(null)
  const [sickLeaveLoading, setSickLeaveLoading] = useState(false)
  const [sickLeaveQuote, setSickLeaveQuote] = useState<{ key: PayrollReopenTrialKey; draft: SickLeaveDraft } | null>(null)
  const reviewedTrial = useRef<TrialInputs | null>(null)
  const [adjustmentDraft, setAdjustmentDraft] = useState<AdjustmentDraft | null>(null)
  const trialVersion = useRef(0)
  const [target, setTarget] = useState<PayrollReopenTarget | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [unknownResult, setUnknownResult] = useState(false)
  const [error, setError] = useState('')
  const observedDetailId = useRef(detailId)
  const refreshDetails = useRef(refreshCurrentDetail)
  refreshDetails.current = refreshCurrentDetail
  const active = target?.revisions.find(row => row.status === 'pending_review')
  const currentDetailId = target?.detail_id ?? detailId
  const canSubmit = !lockReadRequired && (!!active || target?.can_register === true)
  const hasTrialAccess = access.canView('payroll:view_amount', 'payroll') && access.can('payroll:read')
    && access.can(PAYROLL_REOPEN) && access.can('payroll:calculate')
  const hasLockAccess = hasTrialAccess && access.can('payroll:lock')
  const canTrial = !!active && target?.employee_id === employeeId && target.status === 'eligible' && hasTrialAccess
  const canReviewSickLeave = canTrial && access.can(SICK_LEAVE_ASSESS)
  const canReviewAdjustments = canTrial && access.can('payroll:adjust')
  const trialKey = useCallback((revisionId: number, originalDetailId: number): PayrollReopenTrialKey => ({
    taskId, employeeId, detailId: originalDetailId, revisionId, period,
  }), [taskId, employeeId, period])
  const showSickLeaveQuote = canReviewSickLeave && sickLeaveQuote && sickLeaveQuote.key.taskId === taskId
    && sickLeaveQuote.key.employeeId === employeeId && sickLeaveQuote.key.detailId === currentDetailId
    && sickLeaveQuote.key.period === period && sickLeaveQuote.key.revisionId === active?.id ? sickLeaveQuote : null
  const actionBusy = saving || savingTrial || trialLoading || lockingTrial || sickLeaveLoading || !!showSickLeaveQuote
  const revisionId = active?.id ?? null
  const currentDraft = draft?.revisionId === revisionId ? draft : null

  useEffect(() => {
    if (!canTrial) {
      trialVersion.current++
      setTrialResult(null)
    }
  }, [canTrial])

  useEffect(() => {
    if (canReviewSickLeave) return
    if (reviewedTrial.current?.sickLeave) {
      setTrialResult(null)
      reviewedTrial.current = null
    }
    setSickLeaveQuote(null)
  }, [canReviewSickLeave])

  useEffect(() => {
    if (canReviewAdjustments) return
    setAdjustmentDraft(null)
    if (reviewedTrial.current?.adjustment) {
      setTrialResult(null)
      reviewedTrial.current = null
    }
  }, [canReviewAdjustments])

  useEffect(() => {
    if (hasTrialAccess) return
    pendingTrialSave.current = null
    lastSavedTrial.current = null
    setTrialSaveUnconfirmed(false)
    setSavedTrialReadFailed(false)
  }, [hasTrialAccess])

  useEffect(() => {
    if (hasLockAccess) return
    pendingTrialLock.current = null
    setLockConfirmation(null)
    setLockReadRequired(false)
    setLockNotice('')
  }, [hasLockAccess])

  const read = useCallback(async () => {
    if (busy.current || !alive()) return
    busy.current = true
    reviewedTrial.current = null
    setAdjustmentDraft(null)
    setSickLeaveQuote(null)
    setTarget(null)
    setTrialResult(null)
    lastSavedTrial.current = null
    setError('')
    setLockNotice('')
    setTrialNotice('')
    setSavedTrialReadFailed(false)
    setLoading(true)
    const locking = hasLockAccess ? pendingTrialLock.current : null
    let lockReadFinished = !locking
    let viewedTarget: PayrollReopenTarget | null = null
    try {
      const lockReceipt = locking?.receipt ?? (locking ? await payrollReopenApi.readLock(locking.key) : null)
      if (!alive()) return
      viewedTarget = await payrollReopenApi.preview(taskId, employeeId, detailId, period)
      if (!alive()) return
      if (!viewedTarget) {
        pendingTrialSave.current = null
        setTrialSaveUnconfirmed(false)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
        return
      }
      if (locking) {
        const history = viewedTarget.previous_locks?.find(row => row.revision_id === locking.key.revisionId)
        if (lockReceipt && (!history || history.replacement_detail_id !== lockReceipt.replacement_detail_id
          || history.saved_trial_id !== lockReceipt.saved_trial_id || history.calculation_ref !== lockReceipt.calculation_ref
          || history.net_difference !== lockReceipt.net_difference)) {
          throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: lockUnconfirmed })
        }
        if (history) {
          setLockNotice(isLockForTrial(history, locking.candidate)
            ? lockedMessage : '这份工资重开已用另一份修订草稿重新锁定，请查看当前工资明细。')
          pendingTrialLock.current = null
        } else {
          setLockNotice(locking.rejection ?? '未读到本次重新锁定的记录。请核对当前工资和修订草稿后再办理。')
        }
      }
      lockReadFinished = true
      setLockReadRequired(false)
      if (observedDetailId.current !== viewedTarget.detail_id) {
        observedDetailId.current = viewedTarget.detail_id
        setDraft(null)
        setUnknownResult(false)
        refreshDetails.current?.()
      }
      const revision = hasTrialAccess && viewedTarget.status === 'eligible'
        && viewedTarget.revisions.find(row => row.status === 'pending_review')
      if (revision) {
        const key = trialKey(revision.id, viewedTarget.detail_id)
        const pending = pendingTrialSave.current
        const attempted = pending?.candidate.revision_id === revision.id ? pending : null
        const receipt = attempted ? await payrollReopenApi.readSavedTrial(key, attempted.requestKey) : null
        if (!alive()) return
        const latest = await payrollReopenApi.readSavedTrial(key)
        if (!alive()) return
        if (locking && pendingTrialLock.current && (!latest || !sameSavedTrial(locking.candidate, latest))) {
          pendingTrialLock.current = null
          setLockNotice('')
        }
        if (attempted) {
          if (receipt) {
            if (receipt.calculation_ref !== attempted.candidate.calculation_ref
              || (attempted.adjustment && !matchesReopenAdjustmentChoices(receipt, attempted.adjustment))) {
              throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '本次保存的试算凭据未能核对。' })
            }
            const superseded = latest && latest.saved_trial.id > receipt.saved_trial.id
            lastSavedTrial.current = superseded ? latest : receipt
            setTrialResult(lastSavedTrial.current)
            pendingTrialSave.current = null
            if (superseded) setTrialNotice(newerSavedTrial)
          } else {
            lastSavedTrial.current = latest
            if (attempted.includesSickLeave) {
              pendingTrialSave.current = null
              setTrialResult(latest)
              setTrialNotice('未读到本次保存的回执。请重新核对本次病假，再试算和保存。')
            } else {
              setTrialResult(attempted.candidate)
              if (attempted.adjustment) reviewedTrial.current = { candidate: attempted.candidate, adjustment: attempted.adjustment }
              setTrialNotice('未读到本次保存的回执。请核对原试算后，再决定是否重试保存。')
            }
          }
        } else {
          lastSavedTrial.current = latest
          setTrialResult(latest)
          pendingTrialSave.current = null
        }
      } else {
        pendingTrialSave.current = null
        pendingTrialLock.current = null
      }
      setTrialSaveUnconfirmed(false)
      setTarget(viewedTarget)
    } catch (e) {
      if (!alive()) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        pendingTrialLock.current = null
        setLockNotice('')
        pendingTrialSave.current = null
        setTrialSaveUnconfirmed(false)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else if (!lockReadFinished) {
        setError(locking?.receipt ? '已收到重新锁定回执，暂时无法核对当前工资明细。请重新读取办理进度。' : lockUnconfirmed)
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
  }, [alive, taskId, employeeId, detailId, period, hasTrialAccess, hasLockAccess, trialKey])

  useEffect(() => { void read() }, [read])

  async function readSickLeave() {
    if (busy.current || !alive() || !canReviewSickLeave || !active
      || savedTrialReadFailed || trialSaveUnconfirmed || lockReadRequired) return
    const key = trialKey(active.id, currentDetailId)
    const version = ++trialVersion.current
    busy.current = true
    setSickLeaveLoading(true)
    setSickLeaveQuote(null)
    if (trialResult && !trialResult.saved_trial) setTrialResult(null)
    setAdjustmentDraft(null)
    reviewedTrial.current = null
    pendingTrialSave.current = null
    setTrialNotice('')
    setError('')
    try {
      const quote = await payrollReopenApi.quoteSickLeave(key)
      if (!alive() || trialVersion.current !== version) return
      if (quote === null) setTrialNotice('本次无须核对病假，可以直接试算新版工资。')
      else setSickLeaveQuote({ key, draft: quote })
    } catch (e) {
      if (!alive() || trialVersion.current !== version) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        setTarget(null)
        setTrialResult(null)
        setError(noTarget)
      } else {
        setError('暂时无法核对本次病假，请重新读取病假资料。')
      }
    } finally {
      busy.current = false
      if (alive()) setSickLeaveLoading(false)
    }
  }

  async function trial(newSickLeave?: PayrollReopenSickLeaveReview, adjustment?: PayrollReopenAdjustmentChoices) {
    if (busy.current || !alive() || !canTrial || !active || savedTrialReadFailed || trialSaveUnconfirmed || lockReadRequired) return
    if (newSickLeave && (!showSickLeaveQuote || showSickLeaveQuote.draft.quote_ref !== newSickLeave.quote_ref)) return
    if (adjustment && (!canReviewAdjustments || !shownTrial || shownTrial.saved_trial
      || adjustment.reference !== shownTrial.adjustment_review?.reference)) return
    const previous = reviewedTrial.current
    const sickLeave = newSickLeave ?? (previous?.candidate === shownTrial ? previous?.sickLeave : undefined)
    if (sickLeave && !canReviewSickLeave) return
    const version = ++trialVersion.current
    busy.current = true
    reviewedTrial.current = null
    setAdjustmentDraft(null)
    setSickLeaveQuote(null)
    setTrialLoading(true)
    pendingTrialSave.current = null
    setTrialNotice('')
    setTrialResult(null)
    setError('')
    try {
      const result = await payrollReopenApi.trial(trialKey(active.id, currentDetailId), sickLeave, adjustment)
      if (!alive() || trialVersion.current !== version) return
      if (pendingTrialLock.current?.rejection) {
        pendingTrialLock.current = null
        setLockNotice('')
      }
      const saved = lastSavedTrial.current
      if (saved?.revision_id === active.id && saved.calculation_ref === result.calculation_ref
        && hasCompleteReopenAdjustments(saved) === hasCompleteReopenAdjustments(result)) {
        setTrialResult({ ...saved, original_evidence: result.original_evidence })
      } else {
        if (sickLeave || adjustment) reviewedTrial.current = { candidate: result, sickLeave, adjustment }
        setTrialResult(result)
      }
    } catch (e) {
      if (!alive() || trialVersion.current !== version) return
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        lastSavedTrial.current = null
        setTarget(null)
        setDraft(null)
        setUnknownResult(false)
        setError(noTarget)
      } else if (needsSickLeaveReview(e)) {
        setError(canReviewSickLeave ? sickLeaveNeedsReview : sickLeaveNeedsAssessor)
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
      || trialResult.employee_id !== employeeId || trialResult.original_detail_id !== currentDetailId
      || trialResult.revision_id !== active.id || trialResult.period !== period || trialSaveUnconfirmed || savedTrialReadFailed
      || lockReadRequired || showSickLeaveQuote || !canSaveTrial) return
    const reviewed = reviewedTrial.current
    const inputs = reviewed?.candidate === trialResult ? reviewed : null
    const sickLeave = inputs?.sickLeave
    const adjustment = inputs?.adjustment
    if (sickLeave && !canReviewSickLeave) return
    if (adjustment && !canReviewAdjustments) return
    const pending = pendingTrialSave.current
    const attempt = pending?.candidate === trialResult ? pending : {
      candidate: trialResult, requestKey: newRequestId(), includesSickLeave: !!sickLeave, adjustment,
    }
    const key = trialKey(active.id, currentDetailId)
    const version = ++trialVersion.current
    busy.current = true
    setSavingTrial(true)
    setError('')
    setTrialNotice('')
    reviewedTrial.current = null
    try {
      const receipt = await payrollReopenApi.saveTrial(key, attempt.candidate.calculation_ref, attempt.requestKey, sickLeave, adjustment)
      if (!alive() || trialVersion.current !== version) return
      let latest: SavedPayrollReopenTrial | null = null
      try {
        latest = await payrollReopenApi.readSavedTrial(key)
      } catch (e) {
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) throw e
        if (!alive() || trialVersion.current !== version) return
      }
      if (!alive() || trialVersion.current !== version) return
      if (!latest) {
        setSavedTrialReadFailed(true)
        setTrialNotice('本次修订草稿已保存，暂时无法核对最新草稿。请重新读取办理进度。')
      }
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
      } else if (needsSickLeaveReview(e)) {
        setError(canReviewSickLeave ? sickLeaveNeedsReview : sickLeaveNeedsAssessor)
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
    reviewedTrial.current = null
    setAdjustmentDraft(null)
    setSickLeaveQuote(null)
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
        await payrollReopenApi.register(taskId, employeeId, currentDetailId, reason, attempt.requestKey)
      } else {
        await payrollReopenApi.cancel(taskId, employeeId, currentDetailId, attempt.revisionId, reason)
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

  const shownTrial = canTrial && trialResult?.employee_id === employeeId
    && trialResult.revision_id === active?.id && trialResult.period === period
    && trialResult?.original_detail_id === currentDetailId ? trialResult : null
  const adjustmentReview = shownTrial?.adjustment_review
  const decisions = adjustmentDraft && adjustmentDraft.candidate === shownTrial ? adjustmentDraft.decisions : undefined
  const selectedChoices = adjustmentReview ? adjustmentReview.rows.flatMap(row => {
    const decision = decisions?.[row.id] ?? (adjustmentReview.complete ? row.decision : null)
    return decision ? [{ id: row.id, decision }] : []
  }) : []
  const selectedAdjustments: PayrollReopenAdjustmentChoices | undefined = adjustmentReview
    && selectedChoices.length > 0 && selectedChoices.length === adjustmentReview.rows.length
    ? { reference: adjustmentReview.reference, choices: selectedChoices } : undefined
  const adjustmentChanged = !!(shownTrial && adjustmentReview?.complete && decisions
    && (!selectedAdjustments || !matchesReopenAdjustmentChoices(shownTrial, selectedAdjustments)))
  const inputs = reviewedTrial.current
  const canSaveTrial = !!shownTrial && hasCompleteReopenAdjustments(shownTrial)
    && (!adjustmentReview || (canReviewAdjustments && !adjustmentChanged && !!inputs?.adjustment && inputs.candidate === shownTrial))
  const lockable = hasLockAccess && !lockReadRequired && !trialSaveUnconfirmed && !savedTrialReadFailed
    && !pendingTrialLock.current?.rejection && shownTrial?.saved_trial && hasCompleteReopenAdjustments(shownTrial)
    ? { ...shownTrial, saved_trial: shownTrial.saved_trial } : null

  function changeAdjustment(id: number, decision: PayrollReopenAdjustmentDecision) {
    if (!shownTrial || shownTrial.saved_trial || !canReviewAdjustments || actionBusy) return
    setAdjustmentDraft(previous => ({
      candidate: shownTrial,
      decisions: { ...(previous?.candidate === shownTrial ? previous.decisions : {}), [id]: decision },
    }))
  }

  async function lock() {
    if (busy.current || !alive() || !lockable || !lockConfirmation || !sameSavedTrial(lockConfirmation, lockable)) return
    const candidate = lockConfirmation
    const key = trialKey(candidate.revision_id, currentDetailId)
    const previous = pendingTrialLock.current
    const attempt: TrialLockAttempt = previous && sameSavedTrial(candidate, previous.candidate)
      ? previous : { key, candidate, requestKey: newRequestId() }
    busy.current = true
    setLockingTrial(true)
    setLockNotice('')
    setTrialNotice('')
    setError('')
    try {
      const latest = await payrollReopenApi.readSavedTrial(key)
      if (!alive()) return
      if (!latest || !hasCompleteReopenAdjustments(latest) || !sameSavedTrial(candidate, latest)) {
        pendingTrialLock.current = null
        setTrialResult(null)
        lastSavedTrial.current = null
        setLockReadRequired(true)
        setError(lockChanged)
        return
      }
      pendingTrialLock.current = attempt
      attempt.receipt = await payrollReopenApi.lockTrial(key, candidate, attempt.requestKey)
      if (!alive()) return
      setLockReadRequired(true)
      setTarget(null)
      setTrialResult(null)
    } catch (e) {
      if (!alive()) return
      const forbidden = e instanceof ApiError && [401, 403].includes(e.status)
      if (forbidden) {
        pendingTrialLock.current = null
        setTarget(null)
        setDraft(null)
        setUnknownResult(false)
      }
      setTrialResult(null)
      lastSavedTrial.current = null
      setLockReadRequired(true)
      if (forbidden) setError(noTarget)
      else if (e instanceof ApiError && e.status === 409) {
        if (pendingTrialLock.current === attempt) attempt.rejection = e.message
        setError(`${e.message} 请先重新读取办理进度。`)
      } else if (e instanceof ApiError && e.status === 404) setError(lockChanged)
      else if (!pendingTrialLock.current) setError('暂时无法核对最新修订草稿，请重新读取办理进度。')
      else setError(lockUnconfirmed)
      return
    } finally {
      busy.current = false
      if (alive()) {
        setLockConfirmation(null)
        setLockingTrial(false)
      }
    }
    await read()
  }

  const canClose = !saving && !savingTrial && !lockingTrial && !lockConfirmation
  return <><Modal title={title} open footer={null} width={640} onCancel={() => {
    if (canClose) {
      if (lockReadRequired) refreshDetails.current?.()
      close()
    }
  }} closable={canClose} maskClosable={false} keyboard={canClose}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type="info" message="登记和试算期间，工资以当前锁定明细为准。" />
      {loading && <Spin aria-label="正在读取办理进度" />}
      {error && <Alert type="error" message={error} showIcon />}
      {lockNotice && <Alert type="info" message={lockNotice} showIcon />}
      {canTrial && trialNotice && <Alert type="info" message={trialNotice} showIcon />}
      {!loading && (!target || trialSaveUnconfirmed || savedTrialReadFailed || shownTrial || lockReadRequired) && <Space>
        <Button disabled={actionBusy} onClick={() => void read()}>{readAgain}</Button>
      </Space>}
      {target?.status && target.status !== 'eligible' && <Alert type="warning" message={blockedText[target.status]} showIcon />}
      {hasLockAccess && !!target?.previous_locks?.length && <section aria-label="历次重新锁定记录">
        <Typography.Title level={5}>历次重新锁定记录</Typography.Title>
        {target.previous_locks.map(record => <div key={record.revision_id}>
          <div>操作人（重新锁定）　{record.locked_by} · {time.format(new Date(record.locked_at))}</div>
          <div>两版工资的实发差额　{record.net_difference} 元</div>
        </div>)}
        <p>{paymentReminder}</p>
      </section>}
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
        {canReviewSickLeave && <Button loading={sickLeaveLoading}
          disabled={actionBusy || trialSaveUnconfirmed || savedTrialReadFailed || lockReadRequired}
          onClick={() => void readSickLeave()}>核对本次病假</Button>}
        <Button loading={trialLoading} disabled={actionBusy || trialSaveUnconfirmed || savedTrialReadFailed || lockReadRequired}
          onClick={() => void trial()}>试算新版工资</Button>
      </Space>}
      {shownTrial && <>
        <TrialAmounts result={shownTrial} adjustmentChanged={adjustmentChanged} />
        {adjustmentReview ? <PayrollReopenAdjustmentReview review={adjustmentReview} decisions={decisions}
          showRows={canReviewAdjustments} saved={!!shownTrial.saved_trial}
          disabled={actionBusy || trialSaveUnconfirmed || savedTrialReadFailed || lockReadRequired}
          ready={!!selectedAdjustments} change={changeAdjustment}
          recalculate={() => { if (selectedAdjustments) void trial(undefined, selectedAdjustments) }} />
          : !hasCompleteReopenAdjustments(shownTrial) && <Alert type="warning" showIcon
            message="这份工资有原调整，当前试算缺少逐笔核对资料。请重新试算后由获授权的薪资专员核对。" />}
        {!shownTrial.saved_trial && canSaveTrial && <Button type="primary" loading={savingTrial} disabled={actionBusy}
          onClick={() => void saveTrial()}>保存为修订草稿</Button>}
        {lockable && <Button type="primary" loading={lockingTrial} disabled={actionBusy}
          onClick={() => setLockConfirmation(lockable)}>重新锁定工资</Button>}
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
    {showSickLeaveQuote && <SickLeavePayrollReview mode="reopen" employee={title} draft={showSickLeaveQuote.draft}
      close={() => setSickLeaveQuote(null)} confirmReview={review => { void trial(review) }} />}
    <Modal title="确认重新锁定这名员工的工资？" open={!!lockConfirmation && !!lockable} okText="确认重新锁定"
      cancelText="返回核对" onOk={() => void lock()} onCancel={() => setLockConfirmation(null)}
      confirmLoading={lockingTrial} cancelButtonProps={{ disabled: lockingTrial }}
      closable={!lockingTrial} keyboard={!lockingTrial} maskClosable={false}>
      {lockConfirmation && <>
        <p>{title}</p>
        <dl>
          <dt>{lockConfirmation.adjustment_review ? '原工资实发含调整（元）' : '原工资实发（元）'}</dt>
          <dd>{lockConfirmation.adjustment_review?.original_final_net ?? lockConfirmation.original.net_pay}</dd>
          <dt>{lockConfirmation.adjustment_review ? '新版工资实发含调整（元）' : '新版工资实发（元）'}</dt>
          <dd>{lockConfirmation.adjustment_review?.proposed_final_net ?? lockConfirmation.proposed.net_pay}</dd>
          <dt>两版工资的实发差额（元）</dt><dd>{lockConfirmation.net_difference}</dd>
        </dl>
        <p>确认后，这名员工的本月锁定工资将使用新版明细。</p>
        <p>{paymentReminder}</p>
      </>}
    </Modal>
  </>
}
