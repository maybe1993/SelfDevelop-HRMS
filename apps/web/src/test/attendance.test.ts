/**
 * 考勤展示层格式化测试。
 * 这些函数直接决定 HR 看到的工时数字，算错就是误判工资。
 */
import { describe, it, expect } from 'vitest'
import {
  buildMonthGrid,
  dailyExceptionTags,
  formatDuration,
  formatMinute,
  monthRange,
  parseExceptions,
  summarize,
} from '../utils/attendance'

describe('分钟格式化', () => {
  it('普通时间', () => {
    expect(formatMinute(510)).toBe('08:30')
  })

  it('整点补零', () => {
    expect(formatMinute(540)).toBe('09:00')
  })

  it('零点', () => {
    expect(formatMinute(0)).toBe('00:00')
  })

  it('跨日次日', () => {
    expect(formatMinute(1860)).toBe('次日 07:00')
  })

  it('跨日中午', () => {
    expect(formatMinute(1500)).toBe('次日 01:00')
  })

  it('23:59 不是跨日', () => {
    expect(formatMinute(1439)).toBe('23:59')
  })

  it('无效输入', () => {
    expect(formatMinute(NaN)).toBe('—')
  })
})

describe('时长格式化', () => {
  it('整小时', () => {
    expect(formatDuration(480)).toBe('8 小时')
  })

  it('小时加分钟', () => {
    expect(formatDuration(540)).toBe('9 小时')
  })

  it('90 分钟', () => {
    expect(formatDuration(90)).toBe('1 小时 30 分')
  })

  it('不足一小时', () => {
    expect(formatDuration(45)).toBe('45 分')
  })

  it('0 显示为横线而不是「0 分钟」', () => {
    // 「0 分钟」容易被误读为"已计算出 0"，横线表示无数据
    expect(formatDuration(0)).toBe('—')
  })
})

describe('异常标签', () => {
  it('空值返回空数组', () => {
    expect(parseExceptions(null)).toEqual([])
  })

  it('单个异常', () => {
    expect(parseExceptions('late')[0].text).toBe('迟到')
  })

  it('多个异常', () => {
    const r = parseExceptions('late,missing_punch')
    expect(r).toHaveLength(2)
    expect(r[1].text).toBe('缺卡')
  })

  it('旷工为红色', () => {
    expect(parseExceptions('absent')[0].color).toBe('red')
  })

  it('未知标签保留原文', () => {
    // 后端新增异常类型时，HR 至少要看得到原文而不是静默丢失
    const r = parseExceptions('new_kind_2027')
    expect(r[0].text).toBe('new_kind_2027')
  })

  it('忽略空片段', () => {
    expect(parseExceptions('late,,missing_punch')).toHaveLength(2)
  })

  it('去除空格', () => {
    expect(parseExceptions(' late , absent ')).toHaveLength(2)
  })
})

describe('月历网格', () => {
  const today = new Date(2026, 9, 5) // 2026-10-05

  it('固定 6 行 42 格', () => {
    expect(buildMonthGrid(2026, 10, today)).toHaveLength(42)
  })

  it('包含当月第一天', () => {
    const g = buildMonthGrid(2026, 10, today)
    expect(g.some((c) => c.date === '2026-10-01' && c.inMonth)).toBe(true)
  })

  it('周一为一周之首', () => {
    // 2026-10-01 是周四 → 前补 3 格（周一、周二、周三）
    const g = buildMonthGrid(2026, 10, today)
    expect(g[3].date).toBe('2026-10-01')
    expect(g[0].inMonth).toBe(false)
  })

  it('周末被标记', () => {
    const g = buildMonthGrid(2026, 10, today)
    const saturday = g.find((c) => c.date === '2026-10-03')
    expect(saturday?.isWeekend).toBe(true)
  })

  it('今天被标记', () => {
    const g = buildMonthGrid(2026, 10, today)
    expect(g.find((c) => c.date === '2026-10-05')?.isToday).toBe(true)
  })

  it('非本月格被标记', () => {
    const g = buildMonthGrid(2026, 10, today)
    expect(g.filter((c) => c.inMonth).length).toBe(31)
  })
})

describe('月份区间', () => {
  it('31 天月份', () => {
    expect(monthRange(2026, 10)).toEqual({ start: '2026-10-01', end: '2026-10-31' })
  })

  it('2 月闰年', () => {
    expect(monthRange(2024, 2).end).toBe('2024-02-29')
  })

  it('2 月平年', () => {
    expect(monthRange(2026, 2).end).toBe('2026-02-28')
  })

  it('4 月 30 天', () => {
    expect(monthRange(2026, 4).end).toBe('2026-04-30')
  })
})

describe('月度汇总', () => {
  const base = {
    standard_minutes: 480,
    actual_minutes: 540,
    workday_ot_minutes: 60,
    restday_ot_minutes: 0,
    holiday_ot_minutes: 0,
    is_absent: false,
    is_missing_punch: false,
    late_minutes: 0,
    early_leave_minutes: 0,
  }

  it('空数组', () => {
    const s = summarize([])
    expect(s.days).toBe(0)
    expect(s.totalOt).toBe(0)
  })

  it('加班三分累加', () => {
    const s = summarize([
      { ...base, workday_ot_minutes: 60, restday_ot_minutes: 120, holiday_ot_minutes: 180 },
    ])
    expect(s.totalOt).toBe(360)
  })

  it('工时累加', () => {
    const s = summarize([base, base])
    expect(s.standardMinutes).toBe(960)
    expect(s.actualMinutes).toBe(1080)
  })

  it('旷工天数统计', () => {
    const s = summarize([{ ...base, is_absent: true }, base])
    expect(s.absentDays).toBe(1)
  })

  it('迟到或早退都算异常日', () => {
    const s = summarize([{ ...base, late_minutes: 10 }, { ...base, early_leave_minutes: 5 }])
    expect(s.lateDays).toBe(2)
  })

  it('按新版异常标记统计，旧异常标签不覆盖明确状态', () => {
    const row = {
      ...base, late_minutes: 3, early_leave_minutes: 3,
      late_abnormal: false, early_leave_abnormal: true,
      exceptions: 'late,early_leave,missing_punch',
    }
    expect(dailyExceptionTags(row).map(tag => tag.text)).toEqual(['缺卡', '早退'])
    expect(summarize([row, { ...row, early_leave_abnormal: false }]).lateDays).toBe(1)
  })

  it('缺卡天数', () => {
    const s = summarize([{ ...base, is_missing_punch: true }])
    expect(s.missingDays).toBe(1)
  })
})
