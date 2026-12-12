import { api } from './client'

export type PeriodPunctuality = {
  actual_late_minutes?: number
  actual_early_leave_minutes?: number
  late_days: number
  early_leave_days: number
}

export type PeriodReviewSummary = {
  punctuality?: PeriodPunctuality
  scheduled_minutes: number
  actual_minutes: number
  leave_minutes: number
  overtime_minutes: number
  late_minutes: number
  early_leave_minutes: number
  missing_punch_days: number
  absent_days: number
  days: number
}

export type PeriodResponseAction = 'confirmed' | 'feedback'
export type PeriodDecisionAction = 'lock' | 'keep'
export type PeriodReviewState = 'waiting' | 'overdue' | 'confirmed' | 'feedback' | 'kept' | 'locked' | 'unlocked'
export type PeriodReview = {
  id: number
  employee_id?: number
  employee_name?: string
  start_date: string
  end_date: string
  deadline: string
  revision_id: number
  previous_revision_id: number | null
  superseded?: boolean
  published_by_name?: string | null
  published_at: string
  publication_reason: string
  state: PeriodReviewState
  summary: PeriodReviewSummary
  can_respond: boolean
  can_decide?: boolean
  response: { id: number; action: PeriodResponseAction; comment: string | null; at: string } | null
  decision: { id: number; action: PeriodDecisionAction; reason: string; lock_id: number | null; reused_lock: boolean; at: string; actor_name?: string | null } | null
}

export type PublishPeriodReview = {
  employee_id: number
  start_date: string
  end_date: string
  deadline: string
  reason: string
  request_id: string
  expected_revision_id?: number
}

type Result = { items: PeriodReview[]; total: number }
const admin = '/v1/attendance/settings/period-reviews'
const self = '/v1/my/attendance/period-reviews'

export const periodReviewApi = {
  list: (dueOnly: boolean, page: number) => api.get<Result>(`${admin}?due_only=${dueOnly}&page=${page}`),
  mine: (page: number) => api.get<Result>(`${self}?page=${page}`),
  publish: (body: PublishPeriodReview) => api.post<PeriodReview>(`${admin}/publish`, body),
  history: (id: number, own: boolean) => api.get<PeriodReview[]>(`${own ? self : admin}/${id}/history`),
  decide: (id: number, body: { revision_id: number; response_id: number | null; action: PeriodDecisionAction; reason: string }) =>
    api.post<PeriodReview>(`${admin}/${id}/decision`, body),
  respond: (id: number, body: { revision_id: number; action: PeriodResponseAction; comment?: string }) =>
    api.post<PeriodReview>(`${self}/${id}/respond`, body),
}
