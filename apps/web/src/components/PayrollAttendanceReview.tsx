import { useEffect, useState } from 'react'
import { Alert, Button, Descriptions, Input, Modal, Select, Space, Spin, Table } from 'antd'
import { api } from '../api/client'
import type { PeriodPunctuality } from '../api/attendance-period-reviews'
import { PunctualitySummary } from './PeriodReviewSummary'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'

type ReviewDay = {
  work_date: string; source: 'daily' | 'closing' | 'exempt' | 'public'; locked: boolean
  standard_minutes: number; actual_minutes: number; leave_minutes: number; missing_punch: boolean; confirmed_absent_minutes: number
}
type Review = {
  employee_id: number; employee_name: string; pay_month: string; status: 'ready' | 'review'; message: string | null
  period_name: string | null; start_date: string | null; end_date: string | null
  locked_periods: { start_date: string; end_date: string }[]
  totals: { punctuality?: PeriodPunctuality; days_with_record: number; scheduled_days: number; standard_minutes: number; actual_minutes: number
    leave_minutes: number; payable_overtime_minutes: number; late_minutes: number; early_leave_minutes: number
    missing_punch_days: number; confirmed_absent_minutes: number; closing_days: number } | null
  days: ReviewDay[]
}
const sources = { daily: '考勤日报', closing: '锁定时核定', exempt: '考勤豁免', public: '外出或出差核定' }
const minuteLabels = { standard_minutes: '应出勤', actual_minutes: '实际出勤', leave_minutes: '计入考勤的请假',
  payable_overtime_minutes: '计加班费的时长', late_minutes: '工资公式可用的迟到分钟', early_leave_minutes: '工资公式可用的早退分钟', confirmed_absent_minutes: '锁定时核定旷工' } as const

export function PayrollAttendanceReview({ own = false, initialMonth, close }: { own?: boolean; initialMonth: string; close: () => void }) {
  const [month, setMonth] = useState(initialMonth)
  const [staff, setStaff] = useState<StaffOption[]>()
  const [employee, setEmployee] = useState<number>()
  const [staffError, setStaffError] = useState('')
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [data, setData] = useState<Review>()
  const valid = /^[0-9]{4}-(0[1-9]|1[0-2])$/.test(month)
  useEffect(() => {
    if (own) return
    let current = true
    setStaffError('')
    loadStaffOptions('attendance').then(list => { if (current) setStaff(list) })
      .catch(() => { if (current) setStaffError('员工名单暂时无法读取。') })
    return () => { current = false }
  }, [own, refresh])
  useEffect(() => {
    let current = true
    setData(undefined); setError('')
    if (!valid || (!own && !employee)) return
    const query = new URLSearchParams({ pay_month: month })
    if (!own) query.set('employee_id', String(employee))
    api.get<Review>((own ? '/v1/my/attendance' : '/v1/attendance') + '/payroll-month-review?' + query)
      .then(row => {
        if (row.pay_month !== month || (!own && row.employee_id !== employee)) throw new Error('收到的资料与所选员工或月份不符，请重新读取。')
        if (current) setData(row)
      }).catch(e => { if (current) setError(e instanceof Error ? e.message : '考勤暂时无法读取。') })
    return () => { current = false }
  }, [own, valid, employee, month, refresh])
  const matching = data?.pay_month === month && (own || data.employee_id === employee) ? data : undefined
  return <Modal open title={own ? '我的工资月份考勤' : '按工资月份核对考勤'} onCancel={close} footer={null} width={850}>
    <Space wrap>
      {!own && <label>员工 <Select aria-label="核对员工" style={{ width: 220 }} loading={!staff && !staffError}
        allowClear showSearch optionFilterProp="label" placeholder="请选择员工" value={employee}
        options={staff?.map(p => ({ value: p.id, label: p.name + '（' + p.employee_no + '）' }))} onChange={setEmployee} /></label>}
      <label>工资月份 <Input type="month" aria-label="考勤对应的工资月份" value={month} onChange={e => setMonth(e.target.value)} style={{ width: 155 }} /></label>
    </Space>
    {(staffError || error) && <Alert type="warning" message={staffError || error} action={<Button onClick={() => setRefresh(n => n + 1)}>重新读取</Button>} />}
    {!valid && <p>请选择完整的工资月份。</p>}
    {(own || employee) && valid && !error && !matching && <p><Spin /></p>}
    {matching && <>
      {matching.start_date && <p>{matching.employee_name} · {matching.period_name} · {matching.start_date} 至 {matching.end_date}</p>}
      {matching.locked_periods.length > 0 && <p>已锁定的考勤日期：{matching.locked_periods.map(p => p.start_date + ' 至 ' + p.end_date).join('、')}</p>}
      {matching.status === 'review' && <Alert type="warning" showIcon message={matching.message || '本期考勤仍需核对。'} />}
      {matching.totals && <>
        {matching.totals.punctuality && <PunctualitySummary value={matching.totals.punctuality} />}
        <p>实际时长与工资公式使用的分钟数可能不同。是否扣款及扣多少，请以工资方案为准。</p>
        <Descriptions size="small" bordered column={2}>
          <Descriptions.Item label="应出勤天数">{matching.totals.scheduled_days} 天</Descriptions.Item>
          <Descriptions.Item label="有日报天数">{matching.totals.days_with_record} 天</Descriptions.Item>
          {Object.entries(minuteLabels).map(([key, label]) => <Descriptions.Item key={key} label={label}>{matching.totals![key as keyof typeof minuteLabels]} 分钟</Descriptions.Item>)}
          <Descriptions.Item label="缺卡天数">{matching.totals.missing_punch_days} 天</Descriptions.Item>
        </Descriptions>
        {matching.totals.missing_punch_days > 0 && <p>请逐日核对缺卡记录。尚未核定的日期，请先办理补卡。</p>}
        <Table size="small" rowKey="work_date" dataSource={matching.days} pagination={false} scroll={{ x: 660, y: 310 }} columns={[
          { title: '日期', dataIndex: 'work_date' }, { title: '采用的依据', render: (_, row) => sources[row.source] },
          { title: '应出勤（分钟）', dataIndex: 'standard_minutes' }, { title: '实际出勤（分钟）', dataIndex: 'actual_minutes' },
          { title: '已核定旷工（分钟）', dataIndex: 'confirmed_absent_minutes' },
          { title: '考勤锁定', render: (_, row) => row.locked ? '已锁定' : '未锁定' },
        ]} />
      </>}
    </>}
  </Modal>
}
