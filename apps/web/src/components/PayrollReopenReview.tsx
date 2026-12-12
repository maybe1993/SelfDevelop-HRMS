import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Spin } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import { payrollReopenApi, type PayrollReopenTarget } from '../api/payroll-reopen'
import { useCurrentPage } from '../utils/use-current-page'
import { newRequestId } from '../utils/request-id'

type Draft = { revisionId: number | null; text: string; requestKey?: string }
type Props = { taskId: number; employeeId: number; detailId: number; title: string; close: () => void }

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

export function PayrollReopenReview({ taskId, employeeId, detailId, title, close }: Props) {
  const alive = useCurrentPage()
  const busy = useRef(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [target, setTarget] = useState<PayrollReopenTarget | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [unknownResult, setUnknownResult] = useState(false)
  const [error, setError] = useState('')
  const active = target?.revisions.find(row => row.status === 'pending_review')
  const canSubmit = !!active || target?.can_register === true
  const revisionId = active?.id ?? null
  const currentDraft = draft?.revisionId === revisionId ? draft : null

  const read = useCallback(async () => {
    if (busy.current || !alive()) return
    busy.current = true
    setTarget(null)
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

  async function save() {
    if (busy.current || !alive() || !canSubmit || !currentDraft?.text.trim()) return
    const attempt = { ...currentDraft, requestKey: currentDraft.requestKey ?? newRequestId() }
    const reason = attempt.text.trim()
    busy.current = true
    setSaving(true)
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
      {!loading && (canSubmit || (!target && shownDraft)) && <>
        <Input.TextArea aria-label={reasonLabel} placeholder={`请填写${reasonLabel}（最多 300 字）`}
          maxLength={300} value={shownDraft?.text ?? ''} disabled={saving || !target || !!matchingRetry}
          onChange={e => setDraft({ revisionId, text: e.target.value })} />
        {canSubmit && <Button type="primary" loading={saving} disabled={!currentDraft?.text.trim() || saving}
          onClick={() => void save()}>
          {matchingRetry ? (active ? '重试取消重开登记' : '重试登记重开') : (active ? '取消重开登记' : '登记重开')}
        </Button>}
      </>}
    </Space>
  </Modal>
}
