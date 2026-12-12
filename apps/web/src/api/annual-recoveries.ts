import { api, ApiError } from './client'
export interface RecoveryCandidate { employee_id: number; year: number; source_id: string; original_period: string; annual_entitlement: string; annual_paid: string
  gross_overpayment: string; source_overpayment: string; source_revision: string; already_registered: boolean }
export interface RecoveryEvent { id: string; action: 'receipt' | 'payroll_repayment' | 'cancel' | 'recheck' | 'payroll_refund' | 'prior_refund'; basis?: Omit<RecoveryCandidate, 'already_registered'>; locked_through?: string; amount: string; period: string; reason: string; reference: string }
export interface RecoveryState { registration: Omit<RecoveryCandidate, 'already_registered'> & { id: string; receivable_amount: string; effective_period: string; locked_through: string; reason: string; verification_basis: string }
  format?: 'annual-recovery-recheck-v1'; assessment?: Omit<RecoveryState['registration'], 'id'>;
  balance: { remaining: string; received: string; payroll_collected: string; cancelled: string; payroll_refunded?: string; manual_refunded?: string; refund_due?: string }; status: 'open' | 'settled' | 'cancelled' | 'refund_due'; version: number; events: RecoveryEvent[]; used_by_wages: string[] }
export interface RecoveryBook { record_id: number; state: RecoveryState; source_changed: boolean; prior_period?: string | null; recheck_basis?: Omit<RecoveryCandidate, 'already_registered'> | null }
export interface RecoveryResult { employee_id: number; year: number; configuration_token: string; amounts_hidden: boolean; can_manage: boolean
  candidates: RecoveryCandidate[]; books: RecoveryBook[]; latest_locked: string | null; payroll_integration: boolean }
export const recoveryError = (message: string) => new ApiError(409, { code: 'ANNUAL_RECOVERY_CHANGED', message })
const token = (v: unknown) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v)
const money = (v: unknown) => typeof v === 'string' && /^\d+\.\d{2}$/.test(v)
const period = (v: unknown) => typeof v === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(v)
const text = (v: unknown) => typeof v === 'string' && !!v.trim()
function candidate(v: Omit<RecoveryCandidate, 'already_registered'>, employee: number, year: number) {
  return v && v.employee_id === employee && v.year === year && text(v.source_id) && period(v.original_period)
    && v.original_period.startsWith(`${year}-`) && token(v.source_revision)
    && [v.annual_entitlement, v.annual_paid, v.gross_overpayment, v.source_overpayment].every(money)
}
export async function loadRecoveries(employee: number, year: number): Promise<RecoveryResult> {
  const r = await api.get<RecoveryResult>(`/v1/payroll/annual-recoveries/${employee}?year=${year}`)
  if (!r || r.employee_id !== employee || r.year !== year || !token(r.configuration_token) || typeof r.amounts_hidden !== 'boolean'
    || typeof r.can_manage !== 'boolean' || typeof r.payroll_integration !== 'boolean' || !Array.isArray(r.candidates) || !Array.isArray(r.books)
    || (r.latest_locked !== null && !period(r.latest_locked))) throw recoveryError('年度收回资料未读完整，请重新读取。')
  if (r.amounts_hidden) return { ...r, can_manage: false, candidates: [], books: [] }
  if (r.candidates.some(v => !candidate(v, employee, year) || typeof v.already_registered !== 'boolean')
    || new Set(r.candidates.map(v => v.source_id)).size !== r.candidates.length
    || r.books.some(v => !v || typeof v !== 'object')
    || new Set(r.books.map(v => v.record_id)).size !== r.books.length) throw recoveryError('原年度款来源未读完整，请重新读取。')
  for (const book of r.books) {
    const s = book?.state, v = s?.registration
    if (!Number.isSafeInteger(book?.record_id) || book.record_id <= 0 || typeof book.source_changed !== 'boolean'
      || !s || !candidate(v, employee, year) || !text(v.id) || !money(v.receivable_amount)
      || !period(v.effective_period) || !period(v.locked_through) || !text(v.reason) || !text(v.verification_basis)
      || !s.balance || ![s.balance.remaining, s.balance.received, s.balance.payroll_collected, s.balance.cancelled].every(money)
      || !['open', 'settled', 'cancelled', 'refund_due'].includes(s.status) || !Array.isArray(s.events) || s.version !== s.events.length
      || !Array.isArray(s.used_by_wages) || s.used_by_wages.some(v => !text(v))
      || s.events.some(e => !e || typeof e !== 'object') || new Set(s.events.map(e => e.id)).size !== s.events.length || s.events.some(e => !text(e.id) || !money(e.amount) || !period(e.period)
        || !['receipt', 'payroll_repayment', 'cancel', 'recheck', 'payroll_refund', 'prior_refund'].includes(e.action) || !text(e.reason) || typeof e.reference !== 'string'))
      throw recoveryError('年度收回余额或处理历史未读完整，请重新读取。')
    const priorRefunds = s.events.filter(e => e.action === 'prior_refund')
    if ((book.prior_period != null && (!period(book.prior_period) || book.source_changed || book.recheck_basis !== null))
      || (priorRefunds.length === 0 && s.balance.manual_refunded !== undefined)
      || (priorRefunds.length > 0 && (!book.prior_period || !money(s.balance.manual_refunded) || s.balance.manual_refunded === '0.00'
        || priorRefunds.some(e => e.amount === '0.00' || !text(e.reference) || e.reference.trim() === '***'))))
      throw recoveryError('原任期或工资外退还记录未读完整，请重新读取。')
    const assessment = s.assessment
    const sameOrigin = (b: Omit<RecoveryCandidate, 'already_registered'>) => candidate(b, employee, year) && b.source_id === v.source_id && b.original_period === v.original_period
    if ((book.recheck_basis !== undefined && book.recheck_basis !== null && !sameOrigin(book.recheck_basis))
      || (s.format === undefined && (s.status === 'refund_due' || assessment !== undefined || s.balance.refund_due !== undefined || s.balance.payroll_refunded !== undefined || s.events.some(e => e.action === 'recheck' || e.action === 'payroll_refund')))
      || (s.format !== undefined && (s.format !== 'annual-recovery-recheck-v1' || !s.events.some(e => e.action === 'recheck') || !assessment || !sameOrigin(assessment)
        || !money(assessment.receivable_amount) || !period(assessment.effective_period) || !period(assessment.locked_through)
        || !text(assessment.reason) || !text(assessment.verification_basis) || !money(s.balance.refund_due) || !money(s.balance.payroll_refunded)))
      || s.events.some(e => e.action === 'recheck' && (!e.basis || !sameOrigin(e.basis) || !period(e.locked_through) || !text(e.reference))))
      throw recoveryError('重新核定或待退金额未读完整，请重新读取。')
  }
  const activeSources = r.books.filter(b => b.state.status !== 'cancelled').map(b => b.state.registration.source_id)
  if (new Set(activeSources).size !== activeSources.length
    || r.candidates.some(c => c.already_registered !== activeSources.includes(c.source_id)))
    throw recoveryError('原年度款的登记情况不一致，请重新读取后核对。')
  return r
}
