import { api, ApiError } from './client'

export interface SalaryProfile {
  id: number; employee_id: number; effective_from: string
  monthly_salary: string | null; annual_salary: string | null
  annual_payout_mode: string; monthly_payout_ratio: string; currency: string; status: string
}
interface History { employee_id: number; total: number; configuration_token: string; items: SalaryProfile[] }
export const salaryProfileError = (message: string) => new ApiError(409, { code: 'SALARY_CONFIGURATION_CHANGED', message })
// 复制旧档案前完整读取，任何一页变化都不继续保存。
export async function loadSalaryHistory(employee: number): Promise<History> {
  let first: History | null = null
  const items: SalaryProfile[] = []
  for (let page = 1; ; page++) {
    const result = await api.get<History>(`/v1/hr/employees/${employee}/salary-profiles?page=${page}&page_size=200`)
    if (result.employee_id !== employee || !Number.isInteger(result.total) || result.total < 0 || !Array.isArray(result.items)
      || !/^[a-f0-9]{64}$/.test(result.configuration_token)) throw salaryProfileError('薪资档案未读完整，请重新读取。')
    if (!first) first = result
    if (result.total !== first.total || result.configuration_token !== first.configuration_token
      || (!result.items.length && items.length < first.total)) throw salaryProfileError('薪资档案有变化，请重新读取后核对。')
    items.push(...result.items)
    if (items.some(row => row.employee_id !== employee) || items.length > first.total
      || new Set(items.map(row => row.id)).size !== items.length) throw salaryProfileError('薪资档案未读完整，请重新读取。')
    if (items.length === first.total) return { ...first, items }
  }
}
