import { api, ApiError } from './client'
export type ReviewAction = 'recover' | 'waive' | 'receipt'
export interface BalanceSource { source_id: string; period: string; label: string }
export interface Balance { source_id: string; remaining: string; recoverable: string; waived: string; received: string; payroll_collected: string }
export interface BalanceEvent { event_id: number; effective_period: string; action: ReviewAction; amount: string; reason: string; reference: string }
export interface BalanceResult { employee_id: number; configuration_token: string; amounts_hidden: boolean; can_review: boolean
  original_period: string | null; prior_period: string | null; prior_periods: string[]
  state: { employee_id: number; sources: BalanceSource[]; balances: Balance[] } | null; events: BalanceEvent[] }
export const balanceError = (message: string) => new ApiError(409, { code: 'ANNUAL_BALANCE_CHANGED', message })
const money = (s: unknown) => typeof s === 'string' && /^\d+\.\d{2}$/.test(s)
const month = (s: unknown): s is string => typeof s === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(s)

export async function loadBalance(employee: number, priorPeriod: string | null = null): Promise<BalanceResult> {
  const query = priorPeriod === null ? '' : `?${new URLSearchParams({ prior_period: priorPeriod })}`
  const r = await api.get<BalanceResult>(`/v1/payroll/annual-balances/${employee}${query}`)
  if (!r || r.employee_id !== employee || typeof r.configuration_token !== 'string' || !/^[0-9a-f]{64}$/.test(r.configuration_token)
    || typeof r.amounts_hidden !== 'boolean'
    || typeof r.can_review !== 'boolean' || !Array.isArray(r.events) || !Object.prototype.hasOwnProperty.call(r, 'state')
    || (r.original_period !== null && !month(r.original_period))) throw balanceError('待扣款资料未读完整，请重新读取。')
  if (r.prior_period !== priorPeriod || (priorPeriod !== null && r.original_period !== priorPeriod))
    throw balanceError('返回的待扣款任期与选择不一致，请重新读取。')
  if (r.amounts_hidden) return { ...r, can_review: false, original_period: null, prior_periods: [], state: null, events: [] }
  const originalPeriod = r.original_period
  if (!Array.isArray(r.prior_periods) || !r.prior_periods.every(month) || new Set(r.prior_periods).size !== r.prior_periods.length
    || (priorPeriod !== null && !r.prior_periods.includes(priorPeriod))
    || (priorPeriod === null && originalPeriod !== null && r.prior_periods.some(p => p >= originalPeriod)))
    throw balanceError('返回的待扣款任期与选择不一致，请重新读取。')
  const s = r.state
  if (r.can_review && !s) throw balanceError('待扣款资料未读完整，请重新读取。')
  if (s && (s.employee_id !== employee || !Array.isArray(s.sources) || !Array.isArray(s.balances)
    || new Set(s.sources.map(v => v.source_id)).size !== s.sources.length || s.sources.length !== s.balances.length
    || new Set(s.balances.map(v => v.source_id)).size !== s.balances.length
    || s.sources.some(v => typeof v.source_id !== 'string' || !v.source_id || typeof v.label !== 'string' || !month(v.period))
    || s.balances.some(v => !s.sources.some(p => p.source_id === v.source_id)
      || ![v.remaining, v.recoverable, v.waived, v.received, v.payroll_collected].every(money))))
    throw balanceError('待扣款来源或余额未读完整，请重新读取。')
  if (new Set(r.events.map(e => e.event_id)).size !== r.events.length || r.events.some(e => !Number.isSafeInteger(e.event_id) || e.event_id <= 0 || !money(e.amount)
    || !month(e.effective_period)
    || !['recover', 'waive', 'receipt'].includes(e.action) || typeof e.reason !== 'string' || typeof e.reference !== 'string'))
    throw balanceError('核定记录未读完整，请重新读取。')
  return r
}
