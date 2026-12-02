import { api } from '../api/client'
export interface StaffOption { id: number; employee_no: string; name: string }
export async function loadStaffOptions(purpose: 'contract' | 'department-leader' | 'insurance' | 'insurance-coverage' | 'training' | 'payroll' | 'payroll-tax' | 'attendance' | 'leave' | 'piecework' | 'salary-profiles'): Promise<StaffOption[]> {
  const items: StaffOption[] = []
  let expected: number | null = null
  for (let page = 1; ; page++) {
    const result = await api.get<{total:number;items:StaffOption[]}>(`/v1/staff-options/${purpose}?page=${page}&page_size=200`)
    if (!Number.isInteger(result.total) || result.total < 0 || !Array.isArray(result.items)) throw new Error('人员名单未读完整，请重试。')
    if (expected === null) expected = result.total
    if (expected !== result.total || (result.items.length === 0 && items.length < expected)) throw new Error('人员名单有变化，请重试。')
    items.push(...result.items)
    if (new Set(items.map(e => e.id)).size !== items.length || items.length > expected) throw new Error('人员名单未读完整，请重试。')
    if (items.length === expected) return items
  }
}
