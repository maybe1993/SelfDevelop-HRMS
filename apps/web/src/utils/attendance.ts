/**
 * 排班与日考勤展示层格式化工具。
 *
 * 单独抽出便于单测：格式化算错会让 HR 误判工资（8 小时看成 9 小时），
 * 属于必须测的核心逻辑，不该埋在组件里。
 */

/** 分钟 → HH:MM。跨日（>=1440）前缀「次日」。 */
export function formatMinute(minute: number): string {
  if (minute === null || minute === undefined || Number.isNaN(minute)) return '—'
  const m = ((minute % 1440) + 1440) % 1440
  const h = Math.floor(m / 60)
  const mm = m % 60
  const prefix = minute >= 1440 ? '次日 ' : ''
  return `${prefix}${String(h).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
}

/** 分钟 → 可读时长。0 显示为「—」而不是「0 分钟」，避免误读为有数据。 */
export function formatDuration(minutes: number): string {
  if (!minutes || minutes <= 0) return '—'
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h && m) return `${h} 小时 ${m} 分`
  if (h) return `${h} 小时`
  return `${m} 分`
}

export interface ExceptionTag {
  text: string
  color: string
}

export const EXCEPTION_LABELS: Record<string, ExceptionTag> = {
  late: { text: '迟到', color: 'orange' },
  early: { text: '早退', color: 'orange' },
  absent: { text: '旷工', color: 'red' },
  missing_punch: { text: '缺卡', color: 'gold' },
  no_schedule: { text: '未排班', color: 'default' },
}

/**
 * 解析 exceptions 字符串。
 * 未知标签**保留原文**而不是丢弃：后端新增异常类型时，
 * 前端至少要让 HR 看到原文，而不是静默少显示一个异常。
 */
export function parseExceptions(raw: string | null | undefined): ExceptionTag[] {
  if (!raw) return []
  return raw
    .split(',')
    .map((k) => k.trim())
    .filter(Boolean)
    .map((k) => EXCEPTION_LABELS[k] ?? { text: k, color: 'default' })
}

export interface DailyPunctuality {
  actual_late_minutes?: number | null
  actual_early_leave_minutes?: number | null
  late_abnormal?: boolean
  early_leave_abnormal?: boolean
}

interface DailyPunctualityStatus extends DailyPunctuality {
  late_minutes?: number | null
  early_leave_minutes?: number | null
}

export function punctualityAbnormalities(row: DailyPunctualityStatus) {
  return {
    late: row.late_abnormal ?? ((row.late_minutes ?? 0) > 0),
    early: row.early_leave_abnormal ?? ((row.early_leave_minutes ?? 0) > 0),
  }
}

/** 实际分钟独立显示，宽限内的时长也可查阅。 */
export function actualPunctualityText(row: DailyPunctuality): string {
  const parts = []
  if (row.actual_late_minutes != null && row.actual_late_minutes > 0) {
    parts.push(`迟到 ${row.actual_late_minutes} 分钟`)
  }
  if (row.actual_early_leave_minutes != null && row.actual_early_leave_minutes > 0) {
    parts.push(`早退 ${row.actual_early_leave_minutes} 分钟`)
  }
  return parts.join('、') || '—'
}

/** 新版状态覆盖旧异常标签，仍保留缺卡、旷工等其他异常。 */
export function dailyExceptionTags(row: DailyPunctuality & { exceptions: string | null }): ExceptionTag[] {
  const keys = (row.exceptions ?? '').split(',').map(key => key.trim()).filter(key =>
    (key !== 'late' || row.late_abnormal === undefined) &&
    ((key !== 'early' && key !== 'early_leave') || row.early_leave_abnormal === undefined))
  if (row.late_abnormal) keys.push('late')
  if (row.early_leave_abnormal) keys.push('early')
  return parseExceptions([...new Set(keys)].join(','))
}

export interface MonthCell {
  date: string
  day: number
  inMonth: boolean
  isWeekend: boolean
  isToday: boolean
}

/** 生成月历网格（周一为一周之首，含上下月补白）。 */
export function buildMonthGrid(year: number, month: number, today: Date): MonthCell[] {
  const first = new Date(year, month - 1, 1)
  // getDay(): 0=周日 → 转成周一为 0
  const lead = (first.getDay() + 6) % 7
  const cells: MonthCell[] = []

  for (let i = 0; i < 42; i += 1) {
    const d = new Date(year, month - 1, 1 - lead + i)
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const weekday = d.getDay()
    cells.push({
      date: iso,
      day: d.getDate(),
      inMonth: d.getMonth() === month - 1,
      isWeekend: weekday === 0 || weekday === 6,
      isToday:
        d.getFullYear() === today.getFullYear() &&
        d.getMonth() === today.getMonth() &&
        d.getDate() === today.getDate(),
    })
  }
  return cells
}

export function monthRange(year: number, month: number): { start: string; end: string } {
  const last = new Date(year, month, 0).getDate()
  return {
    start: `${year}-${String(month).padStart(2, '0')}-01`,
    end: `${year}-${String(month).padStart(2, '0')}-${String(last).padStart(2, '0')}`,
  }
}

export interface MonthSummary {
  days: number
  standardMinutes: number
  actualMinutes: number
  workdayOt: number
  restdayOt: number
  holidayOt: number
  totalOt: number
  absentDays: number
  lateDays: number
  missingDays: number
}

/** 月度汇总。与后端 summary_by_day 字段语义一致。 */
export function summarize(rows: (DailyPunctualityStatus & {
  standard_minutes: number
  actual_minutes: number
  workday_ot_minutes: number
  restday_ot_minutes: number
  holiday_ot_minutes: number
  is_absent: boolean
  is_missing_punch: boolean
})[]): MonthSummary {
  const sum = (f: (r: (typeof rows)[number]) => number) =>
    rows.reduce((acc, r) => acc + f(r), 0)
  return {
    days: rows.length,
    standardMinutes: sum((r) => r.standard_minutes),
    actualMinutes: sum((r) => r.actual_minutes),
    workdayOt: sum((r) => r.workday_ot_minutes),
    restdayOt: sum((r) => r.restday_ot_minutes),
    holidayOt: sum((r) => r.holiday_ot_minutes),
    totalOt: sum(
      (r) => r.workday_ot_minutes + r.restday_ot_minutes + r.holiday_ot_minutes,
    ),
    absentDays: rows.filter((r) => r.is_absent).length,
    lateDays: rows.filter((r) => {
      const { late, early } = punctualityAbnormalities(r)
      return late || early
    }).length,
    missingDays: rows.filter((r) => r.is_missing_punch).length,
  }
}

/** 展示豁免后的考勤，同时保留API原字段供详情核对。 */
export type ExemptAttendanceResult = { processing_kind?: 'public' | 'closing'; absent_minutes?: number; pending_makeup_minutes?: number; unproved_minutes?: number; standard_minutes: number; actual_minutes: number; late_minutes: number; early_leave_minutes: number; is_absent: boolean; is_missing_punch: boolean; exceptions: string | null; leave_minutes: number; is_full_attendance?: boolean; rest_day?: boolean }
export function attendanceDisplay<T extends object>(row: T & DailyPunctuality & { attendance_result?: ExemptAttendanceResult | null }): T & { raw_attendance?: ExemptAttendanceResult } {
  if (!row.attendance_result) return row
  const { actual_late_minutes, actual_early_leave_minutes, late_abnormal, early_leave_abnormal } = row
  return {
    ...row, ...row.attendance_result, raw_attendance: row as unknown as ExemptAttendanceResult,
    actual_late_minutes, actual_early_leave_minutes, late_abnormal, early_leave_abnormal,
  }
}

/** 原始异常须同时核对结构字段，旧字符串可能没有缺卡标签。 */
export function attendanceExceptionText(row: ExemptAttendanceResult, punctuality?: DailyPunctuality): string {
  const { late, early } = punctualityAbnormalities({ ...row, ...punctuality })
  const keys = [...(row.exceptions?.split(',') ?? []), ...(row.is_absent ? ['absent'] : []),
    ...(row.is_missing_punch ? ['missing_punch'] : [])]
  return dailyExceptionTags({ exceptions: keys.join(','), late_abnormal: late || punctuality?.late_abnormal,
    early_leave_abnormal: early || punctuality?.early_leave_abnormal }).map(t => t.text).join('、') || '无异常'
}

export function punchTimeText(clock: string, zone?: string, instant?: string): string {
  if (!zone || !instant) return clock
  const date = new Date(instant)
  if (!Number.isFinite(date.getTime())) return clock
  const utc = date.toISOString().slice(0, 19).replace('T', ' ')
  return `${clock}（${zone} 当地时间，世界标准时间 ${utc}）`
}
