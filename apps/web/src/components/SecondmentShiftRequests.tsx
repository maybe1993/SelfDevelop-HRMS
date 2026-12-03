import { useEffect, useState } from 'react'
import { Alert, Button, Card, Table } from 'antd'
import { scheduleApi, type ScheduleItem, type ShiftOption } from '../api/schedule'
import { ScheduleChangeRequest } from './ScheduleChangeRequest'

export function SecondmentShiftRequests({ period, onSaved }: { period: string; onSaved: () => void }) {
  const [result, setResult] = useState<{ period: string; rows: ScheduleItem[]; shifts: ShiftOption[]; error?: string }>()
  const [open, setOpen] = useState<ScheduleItem>()
  const [attempt, retry] = useState(0)
  useEffect(() => {
    setOpen(undefined)
    let active = true
    void scheduleApi.ownSecondmentSchedule(period).then(value => {
      if (!Array.isArray(value?.rows) || !Array.isArray(value?.shifts)) {
        throw new Error('借调排班资料读取不完整，请重新读取。')
      }
      if (active) setResult({ period, ...value })
    }).catch(error => {
      if (active) setResult({ period, rows: [], shifts: [],
        error: error instanceof Error ? error.message : '暂时无法读取借调期间的可申请班次。' })
    })
    return () => { active = false }
  }, [period, attempt])

  if (!result || result.period !== period) return null
  if (result.error) return <Alert type="error" showIcon message={result.error}
    action={<Button onClick={() => retry(value => value + 1)}>重新读取借调排班</Button>} />
  if (result.rows.length === 0) return null
  return <Card title="借调期间申请调班" size="small" style={{ marginBottom: 12 }}>
    <Table rowKey="work_date" size="small" pagination={false} dataSource={result.rows} columns={[
      { title: '排班日期', dataIndex: 'work_date' },
      { title: '已生效班次', dataIndex: 'shift_name' },
      { title: '调班', key: 'change', render: (_, row) => <Button onClick={() => setOpen(row)}
        disabled={!row.employee_choice_shift_ids?.length}>申请调班</Button> },
    ]} />
    {open && <ScheduleChangeRequest row={open} employeeName="本人"
      shifts={result.shifts.filter(shift => open.employee_choice_shift_ids?.includes(shift.id))}
      request={scheduleApi.requestOwnSecondmentChange} onClose={() => setOpen(undefined)}
      onSaved={() => { setOpen(undefined); onSaved() }} />}
  </Card>
}
