import { api, ApiError } from './client'

/** 只用于本模块已明确写出的业务提示，未知错误仍由通用组件处理。 */
export function pieceworkInputError(message: string) {
  return new ApiError(409, { code: 'PIECEWORK_REVIEW_REQUIRED', message })
}

export const PIECEWORK_PRICE_MANAGE = 'payroll:piecework_price_manage'
export const PIECEWORK_DECIMAL = /^\d+(?:\.\d{1,4})?$/
export const PRICE_SCOPE_LABEL = { employee: '个人单价', department: '部门单价', company: '公司单价' }
export type PieceworkPriceScope = keyof typeof PRICE_SCOPE_LABEL

export interface PieceworkLineInput {
  project: string
  quantity: string
  unit: string
  source: string
  department_id?: number
  production_month?: string
  work_term?: string
  unit_price?: string
  price_id?: number
}

export interface PieceworkLine extends PieceworkLineInput {
  unit_price: string
  amount?: string
  price_period?: string
  price_scope?: PieceworkPriceScope
}

export interface PieceworkEntry<T extends PieceworkLineInput = PieceworkLineInput> {
  employee_id: number
  expected_version_id: number | null
  lines: T[]
}

export interface PriceDepartment { id: number; name: string }
export interface PieceworkWorkTerm { production_month: string; start: string; end: string; department_ids: number[] }
export interface ProductionOptions { items: PriceDepartment[]; production_months: string[]; work_terms?: PieceworkWorkTerm[] }
export function pieceworkWorkTerms(options?: ProductionOptions, month?: string) {
  return (options?.work_terms ?? []).filter(term => term.production_month === month)
}
export function pieceworkDepartments(options?: ProductionOptions, term?: PieceworkWorkTerm) {
  const items = options?.items ?? []
  return term ? items.filter(department => term.department_ids.includes(department.id)) : items
}

export function isPieceworkDate(value: string) {
  const time = /^\d{4}-\d{2}-\d{2}$/.test(value) ? Date.parse(value) : NaN
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value
}

interface PieceworkQuoteInput {
  employee_id: number
  period: string
  department_id: number
  project: string
  unit: string
  production_month?: string
  work_term?: string
}
export interface PieceworkPriceQuote {
  price_id: number
  scope: PieceworkPriceScope
  effective_period: string
  unit_price: string
  department_id: number
  production_month: string
  work_term?: string
}

export interface SavePieceworkPrice {
  project: string
  unit: string
  effective_period: string
  employee_id: number | null
  department_id: number | null
  unit_price: string
  reason: string
  expected_price_id: number | null
}

export interface PieceworkPriceRecord extends Omit<SavePieceworkPrice, 'expected_price_id'> {
  id: number
  scope: PieceworkPriceScope
}
export interface PieceworkVersion {
  id: number; sheet_id: number; version: number; created_by?: number; is_latest: boolean; amounts_hidden?: boolean
  employee_id?: number; employee_no?: string; employee_name?: string; period?: string
  status: 'pending' | 'approved' | 'rejected'; source_type: string; reason: string; amount: string
  created_at: string; lines?: PieceworkLine[]
  review: { id: number; action: string; actor_id?: number; reason: string; created_at: string } | null
}
export interface PieceworkExplanation {
  period: string; amount: string; lines: PieceworkLine[]; submitted_at: string | null; reviewed_at: string | null; message: string
}
interface Page<T> { total: number; items: T[] }
const root = '/v1/payroll/piecework'
function params(values: Record<string, string | number | undefined>) {
  return new URLSearchParams(Object.entries(values).flatMap(([key, value]) => value === undefined ? [] : [[key, String(value)]]))
}
export const pieceworkApi = {
  prices: (project: string, unit: string, page = 1) =>
    api.get<Page<PieceworkPriceRecord>>(`${root}/prices?${params({ project, unit, page, page_size: 50 })}`),
  priceDepartments: () => api.get<{ items: PriceDepartment[]; can_manage_company: boolean }>(`${root}/price-departments`),
  savePrice: (body: SavePieceworkPrice) => api.post<PieceworkPriceRecord>(`${root}/prices`, body),
  priceOptions: (employee_id: number, period: string, production_month?: string) =>
    api.get<ProductionOptions>(`${root}/price-options?${params({ employee_id, period, production_month })}`),
  quote: async (input: PieceworkQuoteInput) => {
    const quote = await api.get<PieceworkPriceQuote>(`${root}/quote?${params({ ...input })}`)
    if (quote.department_id !== input.department_id || (input.production_month && quote.production_month !== input.production_month)
      || quote.work_term !== input.work_term) {
      throw pieceworkInputError('本次报价与所选生产月份、工作日期或部门不一致，请重新核对。')
    }
    return quote
  },
  list: (period: string, page = 1, employeeId?: number) => api.get<Page<PieceworkVersion>>(
    `${root}/sheets?period=${encodeURIComponent(period)}&page=${page}&page_size=100${employeeId ? `&employee_id=${employeeId}` : ''}`),
  detail: (id: number) => api.get<PieceworkVersion>(`${root}/versions/${id}`),
  versions: (id: number, page = 1) => api.get<Page<PieceworkVersion>>(`${root}/sheets/${id}/versions?page=${page}&page_size=20`),
  submit: (body: { request_id: string; period: string; source_type: 'manual' | 'import'; reason: string; entries: PieceworkEntry[] }) =>
    api.post<{ message: string; version_ids: number[]; unchanged: boolean }>(`${root}/batches`, body),
  review: (id: number, action: 'approved' | 'rejected', reason: string) =>
    api.post<{ message: string; unchanged: boolean }>(`${root}/versions/${id}/review`, { action, reason }),
  mine: (period: string) => api.get<{ period: string; item: PieceworkVersion | null }>(`${root}/my?period=${encodeURIComponent(period)}`),
}

// 导入前完整读取当前提交编号，避免只对第一页校验或以旧表单覆盖他人的更正。
export async function loadPieceworkLatest(period: string): Promise<PieceworkVersion[]> {
  let total: number | null = null
  const result: PieceworkVersion[] = []
  for (let page = 1; ; page++) {
    const response = await pieceworkApi.list(period, page)
    if (!Number.isInteger(response.total) || response.total < 0 || !Array.isArray(response.items)) throw pieceworkInputError('计件资料未读完整，请重试。')
    if (total === null) total = response.total
    if (total !== response.total || (!response.items.length && result.length < total)) throw pieceworkInputError('计件资料有变化，请重新读取后导入。')
    result.push(...response.items)
    if (new Set(result.map(v => v.sheet_id)).size !== result.length || result.length > total) throw pieceworkInputError('计件资料未读完整，请重试。')
    if (result.length === total) return result
  }
}
