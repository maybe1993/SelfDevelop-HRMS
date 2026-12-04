import { Alert, Button, Card, Spin } from 'antd'
import { useEffect, useState } from 'react'
import { portalApi, type CalendarInterval, type MyAttendanceSummary, type MyCalendarRecords } from '../api/portal'
import { buildMonthGrid, formatDuration, formatMinute, punchTimeText } from '../utils/attendance'
import './MyAttendanceCalendar.css'

function intervalsOn(day: string, records: CalendarInterval[]) {
  return records.flatMap(record => {
    if (day < record.start_date || day > record.end_date) return []
    const start = day === record.start_date ? record.start_minute : 0
    const end = day === record.end_date ? record.end_minute : 1440
    return end > start ? [formatMinute(start) + ' 至 ' + (end === 1440 ? '24:00' : formatMinute(end))] : []
  })
}

export function MyAttendanceCalendar({ attendance }: { attendance: MyAttendanceSummary }) {
  const { period } = attendance
  const [records, setRecords] = useState<MyCalendarRecords>()
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let current = true
    setFailed(false)
    setRecords(undefined)
    portalApi.attendanceCalendar(period).then(data => {
      if (data?.period !== period || !Array.isArray(data.punches) || !Array.isArray(data.leave) || !Array.isArray(data.overtime)) {
        throw new Error('月历资料读取不完整')
      }
      if (current) setRecords(data)
    }).catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [period, retry])

  const [year, month] = period.split('-').map(Number)
  const cells = buildMonthGrid(year, month, new Date())
  const schedule = new Map(attendance.schedule?.map(row => [row.work_date, row.shift_name]))
  const days = new Map(attendance.days.map(row => [row.work_date, row]))
  const detail = records?.period === period ? records : undefined
  const weeks = Math.ceil((cells.filter(cell => cell.inMonth).length + cells.findIndex(cell => cell.inMonth)) / 7)

  return <Card size="small" title="我的考勤月历" style={{ marginBottom: 12 }}>
    {failed && <Alert type="warning" message="打卡和已批时段暂时无法读取，可稍后再试。"
      action={<Button onClick={() => setRetry(n => n + 1)}>重新读取</Button>} />}
    {!failed && !detail && <Spin size="small" aria-label="正在读取打卡和已批时段" />}
    <table className="my-attendance-calendar" aria-label={period + ' 考勤月历'}>
      <thead><tr>{['一','二','三','四','五','六','日'].map(d => <th scope="col" key={d}>周{d}</th>)}</tr></thead>
      <tbody>{Array.from({ length: weeks }, (_, week) => <tr key={week}>
        {cells.slice(week * 7, week * 7 + 7).map(cell => {
          if (!cell.inMonth) return <td key={cell.date} />
          const day = days.get(cell.date)
          const punches = detail?.punches.filter(p => p.work_date === cell.date) ?? []
          return <td key={cell.date} aria-label={cell.date}>
            <time dateTime={cell.date}>{cell.day} 日</time>
            <div>{schedule.get(cell.date) ?? '未排班'}</div>
            {punches.map((p, i) => <div key={i}>{p.punch_type === 'punch_in' ? '上班卡' : p.punch_type === 'punch_out' ? '下班卡' : '打卡'} {punchTimeText(formatMinute(p.punch_minute), p.local_timezone, p.occurred_at)}</div>)}
            {intervalsOn(cell.date, detail?.leave ?? []).map((t, i) => <div key={'leave'+i}>已批请假 {t}</div>)}
            {intervalsOn(cell.date, detail?.overtime ?? []).map((t, i) => <div key={'ot'+i}>已批加班 {t}</div>)}
            {day?.needs_recalculation ? <div>日报待更新</div> : day && <>
              {day.actual_minutes != null && <div>出勤 {day.actual_minutes === 0 ? '0 分钟' : formatDuration(day.actual_minutes)}</div>}
              {day.ot_minutes > 0 && <div>已计加班 {formatDuration(day.ot_minutes)}</div>}
            </>}
          </td>
        })}
      </tr>)}</tbody>
    </table>
  </Card>
}
