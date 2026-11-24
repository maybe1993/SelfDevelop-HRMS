import { schedulingApi, type DailyAttendance } from './scheduling'

/** 完整读完可见范围内的当月日报后，才交给工作台汇总。 */
export async function loadAttendanceMonth(start: string, end: string) {
  const rows: DailyAttendance[] = []
  const ids = new Set<number>()
  const days = new Set<string>()
  let total: number | undefined
  for (let page = 1; ; page++) {
    const daily = await schedulingApi.listDaily({ start_date: start, end_date: end, page, page_size: 200 })
    if (!Number.isSafeInteger(daily.total) || daily.total < 0
      || (total !== undefined && total !== daily.total)
      || daily.items.length !== Math.min(200, daily.total - rows.length)) {
      throw new Error('本月考勤资料不完整或已变化，请重新读取')
    }
    total = daily.total
    for (const row of daily.items) {
      const key = `${row.employee_id}:${row.work_date}`
      if (!Number.isSafeInteger(row.id) || row.id <= 0
        || !Number.isSafeInteger(row.employee_id) || row.employee_id <= 0
        || !/^\d{4}-\d{2}-\d{2}$/.test(row.work_date)
        || row.work_date < start || row.work_date > end
        || ids.has(row.id) || days.has(key)) {
        throw new Error('本月考勤资料不完整或已变化，请重新读取')
      }
      ids.add(row.id)
      days.add(key)
      rows.push(row)
    }
    if (rows.length === total) return rows
  }
}
