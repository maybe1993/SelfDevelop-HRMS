import { api } from './client'
import type { StaffOption } from '../utils/staff-options'

export const candidateApi = { list: ({page, page_size}: {page:number;page_size:number}) => api.get<{total:number;items:StaffOption[]}>(`/v1/staff-options/attendance?page=${page}&page_size=${page_size}`) }

/** 考勤设置中的员工候选，按考勤角色范围提供选人所需的工号和姓名，不开放人事档案。 */
export async function loadRosterEmployees() {
  const result: StaffOption[] = []
  const seen = new Set<number>()
  let total: number | undefined
  for (let page = 1; ; page++) {
    const roster = await candidateApi.list({ page, page_size: 200 })
    if (!Number.isSafeInteger(roster.total) || roster.total < 0
      || (total !== undefined && roster.total !== total)
      || roster.items.length !== Math.min(200, roster.total - result.length)) {
      throw new Error('员工名单不完整或已变化，请重新加载')
    }
    total = roster.total
    for (const x of roster.items) {
      if (seen.has(x.id)) throw new Error('员工名单已变化，请重新加载')
      seen.add(x.id)
      result.push(x)
    }
    if (result.length === total) return result
  }
}

export async function loadEmployeeCandidates() {
  return (await loadRosterEmployees()).map(x => ({ id: x.id, name: `${x.name}（${x.employee_no}）` }))
}
