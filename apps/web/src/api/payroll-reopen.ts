import { api, ApiError } from './client'
import type { SickLeaveDraft, SickLeaveReviewDay } from './sick-leave-pay'

export const PAYROLL_REOPEN = 'payroll:reopen'

export interface PayrollReopenEmployee {
  employee_id: number
  detail_id: number
  employee_name: string
  employee_no: string
}

interface PayrollReopenEmployeePage {
  items: PayrollReopenEmployee[]
  total: number
  page: number
  page_size: number
}

const employeePageSize = 20

export interface PayrollReopenRevision {
  id: number
  original_detail_id: number
  status: 'pending_review' | 'cancelled'
  reason: string
  operator: string
  created_at: string
  cancelled_at: string | null
  cancel_reason: string | null
  cancelled_by: string | null
}

export interface PayrollReopenTarget {
  employee_id: number
  detail_id: number
  status: 'eligible' | 'next_month_started' | 'period_needs_review' | 'annual_used_later'
  can_register: boolean
  revisions: PayrollReopenRevision[]
  previous_locks?: PayrollReopenLock[]
}

export interface PayrollReopenLock {
  status: 'locked'
  revision_id: number
  original_detail_id: number
  replacement_detail_id: number
  employee_id: number
  period: string
  saved_trial_id: number
  calculation_ref: string
  net_difference: string
  payment_status: 'unconfirmed'
  locked_by: string
  locked_at: string
}

export interface PayrollReopenAmounts {
  gross_pay: string
  tax: string
  net_pay: string
  si_employee: string
  hf_employee: string
}

const trialItemKinds = ['income', 'deduction', 'statistical', 'tax'] as const

export interface PayrollReopenTrialKey {
  taskId: number
  employeeId: number
  detailId: number
  revisionId: number
  period: string
}

export interface PayrollReopenSickLeaveReview {
  quote_ref: string
  days: SickLeaveReviewDay[]
  confirm_no_days: boolean
}

export type PayrollReopenAdjustmentDecision = 'carry' | 'included'
export interface PayrollReopenAdjustmentChoices {
  reference: string
  choices: { id: number; decision: PayrollReopenAdjustmentDecision }[]
}
export interface PayrollReopenAdjustmentReview {
  reference: string
  complete: boolean
  original_final_net: string
  proposed_final_net: string | null
  rows: {
    id: number
    adjust_type: 'supplement' | 'reversal' | 'correction'
    amount: string
    reason: string
    decision: PayrollReopenAdjustmentDecision | null
  }[]
}

interface PayrollReopenSickLeaveQuote {
  employee_id: number
  revision_id: number
  original_detail_id: number
  period: string
  sick_leave: SickLeaveDraft | null
}

interface PayrollReopenOriginalEvidence {
  adjustment_count: number
  payslip_issued: boolean
  payslip_acknowledged: boolean
  bank_export_count: number | null
  payment_status: 'unconfirmed'
}

export interface PayrollReopenTrial {
  revision_id: number
  status: 'trial_review'
  employee_id: number
  period: string
  original_detail_id: number
  original: PayrollReopenAmounts
  original_evidence?: PayrollReopenOriginalEvidence | null
  adjustment_review?: PayrollReopenAdjustmentReview
  proposed: PayrollReopenAmounts
  net_difference: string
  later_tax_review_required: boolean
  calculation_ref: string
  saved_trial: { id: number; operator: string; created_at: string } | null
  items: { name: string; amount: string; item_type: typeof trialItemKinds[number] }[]
}

export type SavedPayrollReopenTrial = PayrollReopenTrial & {
  saved_trial: NonNullable<PayrollReopenTrial['saved_trial']>
}

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function hasDate(value: unknown): value is string {
  return typeof value === 'string' && Number.isFinite(Date.parse(value))
}

function validRevision(row: PayrollReopenRevision | undefined, detailId: number) {
  if (!row || !Number.isSafeInteger(row.id) || row.id <= 0 || row.original_detail_id !== detailId
    || !hasText(row.reason) || !hasText(row.operator) || !hasDate(row.created_at)) return false
  if (row.status === 'pending_review') {
    return row.cancelled_at === null && row.cancel_reason === null && row.cancelled_by === null
  }
  return row.status === 'cancelled' && hasDate(row.cancelled_at) && hasText(row.cancel_reason) && hasText(row.cancelled_by)
}

function incompleteResponse() {
  return new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '未收到完整的工资重开记录，请重新读取办理进度。' })
}

function validAmount(value: unknown): value is string {
  return typeof value === 'string' && value === value.trim() && /^-?\d{1,18}(?:\.\d{1,4})?$/.test(value)
}

function amountUnits(value: string): bigint {
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.')
  const units = BigInt(whole) * 10000n + BigInt(fraction.padEnd(4, '0'))
  return value.startsWith('-') ? -units : units
}

function isRecordId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function validCalculationRef(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)
}

function validLock(row: PayrollReopenLock | null | undefined, employeeId: number, period: string): row is PayrollReopenLock {
  return !!row && row.status === 'locked' && row.employee_id === employeeId && row.period === period
    && isRecordId(row.revision_id) && isRecordId(row.saved_trial_id) && isRecordId(row.original_detail_id)
    && isRecordId(row.replacement_detail_id) && row.original_detail_id !== row.replacement_detail_id
    && validCalculationRef(row.calculation_ref) && validAmount(row.net_difference)
    && row.payment_status === 'unconfirmed' && hasText(row.locked_by) && hasDate(row.locked_at)
}

function validLockHistory(target: PayrollReopenTarget, selectedDetailId: number, period: string) {
  const history = target.previous_locks === undefined ? [] : target.previous_locks
  if (!Array.isArray(history)) return false
  const detailIds = new Set<number>()
  const revisionIds = new Set<number>()
  let expectedDetailId = history[0]?.original_detail_id ?? target.detail_id
  for (const lock of history) {
    if (!validLock(lock, target.employee_id, period) || lock.original_detail_id !== expectedDetailId
      || detailIds.has(lock.original_detail_id) || revisionIds.has(lock.revision_id)) return false
    detailIds.add(lock.original_detail_id)
    revisionIds.add(lock.revision_id)
    expectedDetailId = lock.replacement_detail_id
  }
  return expectedDetailId === target.detail_id && !detailIds.has(target.detail_id)
    && (selectedDetailId === target.detail_id || detailIds.has(selectedDetailId))
    && target.revisions.every(revision => !revisionIds.has(revision.id))
}

export function isLockForTrial(lock: PayrollReopenLock, trial: SavedPayrollReopenTrial) {
  return lock.revision_id === trial.revision_id && lock.employee_id === trial.employee_id && lock.period === trial.period
    && lock.original_detail_id === trial.original_detail_id
    && lock.saved_trial_id === trial.saved_trial.id && lock.calculation_ref === trial.calculation_ref
    && amountUnits(lock.net_difference) === amountUnits(trial.net_difference)
}

function validAmounts(value: PayrollReopenAmounts | undefined): value is PayrollReopenAmounts {
  return !!value && validAmount(value.gross_pay) && validAmount(value.tax) && validAmount(value.net_pay)
    && validAmount(value.si_employee) && validAmount(value.hf_employee)
}

function validOriginalEvidence(value: PayrollReopenTrial['original_evidence']) {
  return value === undefined || value === null || (
    Number.isSafeInteger(value.adjustment_count) && value.adjustment_count >= 0
    && typeof value.payslip_issued === 'boolean' && typeof value.payslip_acknowledged === 'boolean'
    && (value.bank_export_count === null
      || (Number.isSafeInteger(value.bank_export_count) && value.bank_export_count >= 0))
    && value.payment_status === 'unconfirmed'
  )
}

export function hasCompleteReopenAdjustments(trial: PayrollReopenTrial): boolean {
  return trial.adjustment_review?.complete ?? !trial.original_evidence?.adjustment_count
}

export function matchesReopenAdjustmentChoices(
  result: PayrollReopenTrial, requested: PayrollReopenAdjustmentChoices,
): boolean {
  const review = result.adjustment_review
  if (!review?.complete || review.reference !== requested.reference || review.rows.length !== requested.choices.length
      || !requested.choices.length) return false
  const choices = new Map(requested.choices.map(choice => [choice.id, choice.decision]))
  return choices.size === requested.choices.length && review.rows.every(row => choices.get(row.id) === row.decision)
}

function validAdjustmentReview(result: PayrollReopenTrial): boolean {
  const review = result.adjustment_review
  const original = amountUnits(result.original.net_pay)
  const proposed = amountUnits(result.proposed.net_pay)
  const difference = amountUnits(result.net_difference)
  if (review === undefined) return proposed - original === difference
  if (!review || !validCalculationRef(review.reference) || typeof review.complete !== 'boolean'
    || !validAmount(review.original_final_net) || !Array.isArray(review.rows)
    || review.rows.some(row => !row || !isRecordId(row.id) || !['supplement', 'reversal', 'correction'].includes(row.adjust_type)
      || !validAmount(row.amount) || typeof row.reason !== 'string'
      || (row.decision !== null && row.decision !== 'carry' && row.decision !== 'included'))
    || new Set(review.rows.map(row => row.id)).size !== review.rows.length) return false
  const count = result.original_evidence?.adjustment_count
  if (count === 0 || (count !== undefined && review.rows.length && review.rows.length !== count)) return false
  const originalFinal = amountUnits(review.original_final_net)
  if (review.rows.length && original + review.rows.reduce((sum, row) => sum + amountUnits(row.amount), 0n) !== originalFinal) {
    return false
  }
  if (!review.complete) return review.proposed_final_net === null && proposed - original === difference
  if (!validAmount(review.proposed_final_net) || review.rows.some(row => row.decision === null)) return false
  const proposedFinal = amountUnits(review.proposed_final_net)
  const carried = review.rows.reduce((sum, row) => row.decision === 'carry' ? sum + amountUnits(row.amount) : sum, 0n)
  return proposedFinal - originalFinal === difference && (!review.rows.length || proposed + carried === proposedFinal)
}

function reopenPath(taskId: number) {
  return `/v1/payroll/tasks/${taskId}/reopen`
}

function trialPath(key: PayrollReopenTrialKey) {
  return `${reopenPath(key.taskId)}/revisions/${key.revisionId}/trial`
}

function validSickLeaveQuote(draft: SickLeaveDraft | undefined): draft is SickLeaveDraft {
  return !!draft && draft.status === 'pending' && draft.review === null && draft.result === null
    && validCalculationRef(draft.quote_ref) && (draft.reason === null || typeof draft.reason === 'string')
    && (draft.can_review === undefined || typeof draft.can_review === 'boolean')
    && Array.isArray(draft.days) && draft.days.every(day => day && hasDate(day.date)
      && validCalculationRef(day.attendance_ref) && Number.isSafeInteger(day.scheduled_minutes)
      && day.scheduled_minutes >= 0 && Number.isSafeInteger(day.sick_minutes) && day.sick_minutes >= 0
      && (day.duration_mode === null || ['continuous', 'calendar_year', 'none'].includes(day.duration_mode)))
    && new Set(draft.days.map(day => day.date)).size === draft.days.length
    && Array.isArray(draft.items) && draft.items.every(item => item && hasText(item.code)
      && hasText(item.name) && validAmount(item.amount) && typeof item.type === 'string')
}

function validTrial(result: PayrollReopenTrial | null | undefined, key: PayrollReopenTrialKey): result is PayrollReopenTrial {
  if (!result || result.status !== 'trial_review' || result.revision_id !== key.revisionId
    || result.employee_id !== key.employeeId || result.original_detail_id !== key.detailId || result.period !== key.period
    || !validAmounts(result.original) || !validOriginalEvidence(result.original_evidence)
    || !validAmounts(result.proposed) || !validAmount(result.net_difference)
    || !validAdjustmentReview(result)
    || typeof result.later_tax_review_required !== 'boolean'
    || !validCalculationRef(result.calculation_ref) || !Array.isArray(result.items) || !result.items.length
    || result.items.some(item => !item || !hasText(item.name) || !validAmount(item.amount)
      || !trialItemKinds.includes(item.item_type))) return false
  const saved = result.saved_trial
  return saved === null || (!!saved && Number.isSafeInteger(saved.id) && saved.id > 0
    && hasText(saved.operator) && hasDate(saved.created_at))
}

export const payrollReopenApi = {
  async listEmployees(taskId: number, page: number): Promise<PayrollReopenEmployeePage> {
    const result = await api.get<PayrollReopenEmployeePage>(
      `${reopenPath(taskId)}/employees?page=${page}&page_size=${employeePageSize}`,
    )
    if (!Array.isArray(result?.items) || result.page !== page || result.page_size !== employeePageSize
      || !Number.isSafeInteger(result.total) || result.total < 0
      || result.items.length !== Math.min(employeePageSize, Math.max(0, result.total - (page - 1) * employeePageSize))
      || result.items.some(row => !row || !Number.isSafeInteger(row.employee_id) || row.employee_id <= 0
        || !Number.isSafeInteger(row.detail_id) || row.detail_id <= 0 || !hasText(row.employee_name) || !hasText(row.employee_no))
      || new Set(result.items.map(row => row.employee_id)).size !== result.items.length
      || new Set(result.items.map(row => row.detail_id)).size !== result.items.length) throw incompleteResponse()
    return {
      page: result.page, page_size: result.page_size, total: result.total,
      items: result.items.map(({ employee_id, detail_id, employee_name, employee_no }) => ({
        employee_id, detail_id, employee_name, employee_no,
      })),
    }
  },
  async preview(taskId: number, employeeId: number, detailId: number, period: string): Promise<PayrollReopenTarget | null> {
    const result = await api.post<{ items: PayrollReopenTarget[] }>(`${reopenPath(taskId)}/preview`, {
      employee_ids: [employeeId],
    })
    if (!Array.isArray(result?.items)) throw incompleteResponse()
    if (result.items.length === 0) return null
    const [target] = result.items
    if (result.items.length !== 1 || !target || target.employee_id !== employeeId || !isRecordId(target.detail_id)
      || !['eligible', 'next_month_started', 'period_needs_review', 'annual_used_later'].includes(target.status)
      || typeof target.can_register !== 'boolean' || !Array.isArray(target.revisions)
      || target.revisions.some(row => !validRevision(row, target.detail_id))
      || new Set(target.revisions.map(row => row.id)).size !== target.revisions.length
      || !validLockHistory(target, detailId, period)) throw incompleteResponse()
    const pendingCount = target.revisions.filter(row => row.status === 'pending_review').length
    if (pendingCount > 1 || target.can_register !== (target.status === 'eligible' && pendingCount === 0)) {
      throw incompleteResponse()
    }
    return target
  },
  async register(taskId: number, employeeId: number, detailId: number, reason: string, requestKey: string) {
    const row = await api.post<PayrollReopenRevision>(`${reopenPath(taskId)}/revisions`, {
      employee_id: employeeId, reason, request_key: requestKey,
    })
    if (!validRevision(row, detailId) || row.reason !== reason) throw incompleteResponse()
    return row
  },
  async quoteSickLeave(key: PayrollReopenTrialKey): Promise<SickLeaveDraft | null> {
    const result = await api.post<PayrollReopenSickLeaveQuote>(`${trialPath(key)}/sick-leave`, { employee_id: key.employeeId })
    if (!result || result.employee_id !== key.employeeId || result.revision_id !== key.revisionId
      || result.original_detail_id !== key.detailId || result.period !== key.period) throw incompleteResponse()
    if (result.sick_leave === null) return null
    if (!validSickLeaveQuote(result.sick_leave)) throw incompleteResponse()
    return result.sick_leave
  },
  async trial(key: PayrollReopenTrialKey, sickLeaveReview?: PayrollReopenSickLeaveReview,
    adjustmentReview?: PayrollReopenAdjustmentChoices) {
    const result = await api.post<PayrollReopenTrial>(trialPath(key), {
      employee_id: key.employeeId,
      ...(sickLeaveReview ? { sick_leave_review: sickLeaveReview } : {}),
      ...(adjustmentReview ? { adjustment_review: adjustmentReview } : {}),
    })
    if (!validTrial(result, key) || result.saved_trial !== null
      || (adjustmentReview && !matchesReopenAdjustmentChoices(result, adjustmentReview))) throw incompleteResponse()
    return result
  },
  async readSavedTrial(key: PayrollReopenTrialKey, requestKey?: string): Promise<SavedPayrollReopenTrial | null> {
    const query = new URLSearchParams({ employee_id: String(key.employeeId) })
    if (requestKey !== undefined) query.set('request_key', requestKey)
    const result = await api.get<PayrollReopenTrial | null>(`${trialPath(key)}/saved?${query}`)
    if (result === null) return null
    if (!validTrial(result, key) || !result.saved_trial) throw incompleteResponse()
    return { ...result, saved_trial: result.saved_trial }
  },
  async saveTrial(key: PayrollReopenTrialKey, calculationRef: string, requestKey: string,
    sickLeaveReview?: PayrollReopenSickLeaveReview, adjustmentReview?: PayrollReopenAdjustmentChoices): Promise<SavedPayrollReopenTrial> {
    const result = await api.post<PayrollReopenTrial>(`${trialPath(key)}/save`, {
      employee_id: key.employeeId, calculation_ref: calculationRef, request_key: requestKey,
      ...(sickLeaveReview ? { sick_leave_review: sickLeaveReview } : {}),
      ...(adjustmentReview ? { adjustment_review: adjustmentReview } : {}),
    })
    if (!validTrial(result, key) || !result.saved_trial || result.calculation_ref !== calculationRef
      || !hasCompleteReopenAdjustments(result)
      || (adjustmentReview && !matchesReopenAdjustmentChoices(result, adjustmentReview))) throw incompleteResponse()
    return { ...result, saved_trial: result.saved_trial }
  },
  async readLock(key: PayrollReopenTrialKey): Promise<PayrollReopenLock | null> {
    const query = new URLSearchParams({ employee_id: String(key.employeeId) })
    const result = await api.get<PayrollReopenLock | null>(`${trialPath(key)}/lock?${query}`)
    if (result === null) return null
    if (!validLock(result, key.employeeId, key.period) || result.revision_id !== key.revisionId
      || result.original_detail_id !== key.detailId) throw incompleteResponse()
    return result
  },
  async lockTrial(key: PayrollReopenTrialKey, draft: SavedPayrollReopenTrial, requestKey: string) {
    if (!validTrial(draft, key) || !draft.saved_trial || !hasCompleteReopenAdjustments(draft)) throw incompleteResponse()
    const result = await api.post<PayrollReopenLock>(`${trialPath(key)}/lock`, {
      employee_id: key.employeeId, saved_trial_id: draft.saved_trial.id,
      calculation_ref: draft.calculation_ref, request_key: requestKey,
    })
    if (!validLock(result, key.employeeId, key.period) || !isLockForTrial(result, draft)) throw incompleteResponse()
    return result
  },
  async cancel(taskId: number, employeeId: number, detailId: number, revisionId: number, reason: string) {
    const row = await api.post<PayrollReopenRevision>(`${reopenPath(taskId)}/revisions/${revisionId}/cancel`, {
      employee_id: employeeId, reason,
    })
    if (!validRevision(row, detailId) || row.id !== revisionId || row.status !== 'cancelled' || row.cancel_reason !== reason) {
      throw incompleteResponse()
    }
    return row
  },
}
