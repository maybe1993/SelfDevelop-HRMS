import { api, ApiError } from './client'

/** 只用于本模块已明确写出的业务提示，未知错误仍由通用组件处理。 */
export function pieceworkInputError(message: string) {
  return new ApiError(409, { code: 'PIECEWORK_REVIEW_REQUIRED', message })
}

export interface PieceworkLine {
  project: string; quantity: string; unit: string; unit_price: string; source: string; amount?: string
}
export interface PieceworkEntry {
  employee_id: number; expected_version_id: number | null; lines: PieceworkLine[]
}
export interface PieceworkVersion {
  id: number; sheet_id: number; version: number; created_by?: number; is_latest: boolean
  employee_id?: number; employee_no?: string; employee_name?: string; period?: string
  status: 'pending' | 'approved' | 'rejected'; source_type: string; reason: string; amount: string
  created_at: string; lines?: PieceworkLine[]
  review: { id: number; action: string; actor_id?: number; reason: string; created_at: string } | null
}
export interface PieceworkExplanation {
  period: string; amount: string; lines: PieceworkLine[]; submitted_at: string; reviewed_at: string; message: string
}
interface Page<T> { total: number; items: T[] }
const root = '/v1/payroll/piecework'
export const pieceworkApi = {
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
