import { hrApi, type RosterItem } from './hr'

/** 考勤设置中的员工候选，沿用花名册接口的查看范围。 */
export async function loadRosterEmployees() {
  const result: RosterItem[] = []
  const seen = new Set<number>()
  let total: number | undefined
  for (let page = 1; ; page++) {
    const roster = await hrApi.roster({ page, page_size: 200 })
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
