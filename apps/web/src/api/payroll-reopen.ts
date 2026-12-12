import { api, ApiError } from './client'

export const PAYROLL_REOPEN = 'payroll:reopen'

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
  status: 'eligible' | 'next_month_started' | 'period_needs_review'
  can_register: boolean
  revisions: PayrollReopenRevision[]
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

function reopenPath(taskId: number) {
  return `/v1/payroll/tasks/${taskId}/reopen`
}

export const payrollReopenApi = {
  async preview(taskId: number, employeeId: number, detailId: number): Promise<PayrollReopenTarget | null> {
    const result = await api.post<{ items: PayrollReopenTarget[] }>(`${reopenPath(taskId)}/preview`, {
      employee_ids: [employeeId],
    })
    if (!Array.isArray(result?.items)) throw incompleteResponse()
    if (result.items.length === 0) return null
    const [target] = result.items
    if (result.items.length !== 1 || !target || target.employee_id !== employeeId || target.detail_id !== detailId
      || !['eligible', 'next_month_started', 'period_needs_review'].includes(target.status)
      || typeof target.can_register !== 'boolean' || !Array.isArray(target.revisions)
      || target.revisions.some(row => !validRevision(row, detailId))
      || new Set(target.revisions.map(row => row.id)).size !== target.revisions.length) throw incompleteResponse()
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
