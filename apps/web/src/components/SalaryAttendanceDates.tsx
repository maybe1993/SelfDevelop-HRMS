import dayjs from 'dayjs'

export interface SalaryAttendancePeriod { start_date: string; end_date: string }

function validDay(day: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && dayjs(day).format('YYYY-MM-DD') === day
}

export function SalaryAttendanceDates({ value }: { value?: SalaryAttendancePeriod | null }) {
  if (!value || !validDay(value.start_date) || !validDay(value.end_date) || value.end_date < value.start_date) {
    return <p>这份工资明细的考勤起止日期待核对。</p>
  }
  return <p>本次工资采用的考勤日期为 {value.start_date} 至 {value.end_date}。</p>
}
