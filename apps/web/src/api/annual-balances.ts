import { api, ApiError } from './client'
export type ReviewAction = 'recover' | 'waive' | 'receipt'
export interface BalanceSource { source_id: string; period: string; label: string }
export interface Balance { source_id: string; remaining: string; recoverable: string; waived: string; received: string; payroll_collected: string }
export interface BalanceEvent { event_id: number; effective_period: string; action: ReviewAction; amount: string; reason: string; reference: string }
export interface BalanceResult { employee_id: number; configuration_token: string; amounts_hidden: boolean; can_review: boolean
  original_period: string | null; state: { employee_id: number; sources: BalanceSource[]; balances: Balance[] } | null; events: BalanceEvent[] }
export const balanceError = (message: string) => new ApiError(409, { code: 'ANNUAL_BALANCE_CHANGED', message })
const money = (s: unknown) => typeof s === 'string' && /^\d+\.\d{2}$/.test(s)
export async function loadBalance(employee: number): Promise<BalanceResult> {
  const r = await api.get<BalanceResult>(`/v1/payroll/annual-balances/${employee}`)
  if (r.employee_id !== employee || !/^[0-9a-f]{64}$/.test(r.configuration_token) || typeof r.amounts_hidden !== 'boolean'
    || typeof r.can_review !== 'boolean' || !Array.isArray(r.events) || !Object.prototype.hasOwnProperty.call(r, 'state')
    || (r.original_period !== null && !/^\d{4}-(0[1-9]|1[0-2])$/.test(r.original_period))) throw balanceError('待扣款资料未读完整，请重新读取。')
  if (r.amounts_hidden) return { ...r, can_review: false, state: null, events: [] }
  const s = r.state
  if (r.can_review && !s) throw balanceError('待扣款资料未读完整，请重新读取。')
  if (s && (s.employee_id !== employee || !Array.isArray(s.sources) || !Array.isArray(s.balances)
    || new Set(s.sources.map(v => v.source_id)).size !== s.sources.length || s.sources.length !== s.balances.length
    || new Set(s.balances.map(v => v.source_id)).size !== s.balances.length
    || s.sources.some(v => typeof v.source_id !== 'string' || !v.source_id || typeof v.label !== 'string' || !/^\d{4}-\d{2}$/.test(v.period))
    || s.balances.some(v => !s.sources.some(p => p.source_id === v.source_id)
      || ![v.remaining, v.recoverable, v.waived, v.received, v.payroll_collected].every(money))))
    throw balanceError('待扣款来源或余额未读完整，请重新读取。')
  if (new Set(r.events.map(e => e.event_id)).size !== r.events.length || r.events.some(e => !Number.isSafeInteger(e.event_id) || e.event_id <= 0 || !money(e.amount)
    || !/^\d{4}-(0[1-9]|1[0-2])$/.test(e.effective_period)
    || !['recover', 'waive', 'receipt'].includes(e.action) || typeof e.reason !== 'string' || typeof e.reference !== 'string'))
    throw balanceError('核定记录未读完整，请重新读取。')
  return r
}
