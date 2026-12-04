import { useState } from 'react'
import { Alert, Button, Card, Form, Input, Select, Space } from 'antd'
import { api } from '../api/client'
import { useAttendanceAccess } from './AttendanceAccess'

const path = '/v1/attendance/settings/group-timezone-effective'
const MAX_EMPLOYEES = 200
type Group = { id: number; name: string; timezone: string; status: string }
type RecordRow = {employee_id: number; group_name: string; timezone: string; effective_date: string}
type Props = {groups: Group[]; employees: {id: number; name: string}[]; ready: boolean}

export function GroupTimezoneEffective({groups, employees, ready}: Props) {
  const access = useAttendanceAccess()
  const canWrite = access.can('write')
  const [groupId, setGroupId] = useState<number>()
  const [ids, setIds] = useState<number[]>([])
  const [date, setDate] = useState('')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{type:'error'|'success'|'info'; text:string}>()
  const group = groups.find(g => g.id === groupId && g.status === 'active')
  const complete = ready && ids.length > 0 && ids.length <= MAX_EMPLOYEES &&
    ids.every(id => employees.some(e => e.id === id)) && !!date
  async function handle(save: boolean) {
    if (!complete || busy || (save ? !canWrite || !group : ids.length !== 1)) return
    setBusy(true)
    setFeedback(undefined)
    try {
      if (save && group) {
        const result = await api.post<{items: RecordRow[]; unchanged: boolean}>(path, {
          group_id: group.id, employee_ids: ids, effective_date: date, expected_timezone: group.timezone,
        })
        if (result.items.length !== ids.length || !ids.every(id => result.items.some(row =>
          row.employee_id === id && row.timezone === group.timezone && row.effective_date === date))) {
          throw new Error('保存结果需要核对，请按员工查询当日时区。')
        }
        setFeedback({type:'success', text: result.unchanged ? '这些员工已登记过相同的生效安排。'
          : '已为 ' + ids.length + ' 名员工登记时区，从 ' + date + ' 开始的班次使用 ' + group.timezone + '。'})
      } else {
        const result = await api.get<{effective: RecordRow | null}>(path + '?employee_id=' + ids[0] + '&schedule_date=' + date)
        const row = result.effective
        setFeedback({type:'info', text: row ? date + ' 的班次使用 ' + row.timezone + '（' + row.group_name + '，自 ' + row.effective_date + ' 生效）。'
          : '这一天没有已登记的员工时区安排。'})
      }
    } catch (error) {
      setFeedback({type:'error', text:error instanceof Error ? error.message : '时区安排暂时无法核对，请稍后重试。'})
    } finally { setBusy(false) }
  }
  return <Card size="small" title="员工排班时区" style={{marginTop:12}}>
    <p>按排班开始日期确定时区。跨夜班从上班到下班使用同一时区。</p>
    <Form layout="vertical" disabled={busy} onValuesChange={() => setFeedback(undefined)}>
      <Form.Item label="员工" extra={canWrite ? `查询时选择 1 人，每次登记最多 ${MAX_EMPLOYEES} 人。` : undefined}>
        <Select<number | number[]> aria-label="员工" mode={canWrite ? 'multiple' : undefined}
          maxCount={canWrite ? MAX_EMPLOYEES : undefined} value={canWrite ? ids : ids[0]} disabled={!ready || busy}
          showSearch optionFilterProp="label" options={employees.map(e => ({value:e.id, label:e.name}))}
          onChange={value => {setIds(Array.isArray(value) ? value : [value]); setFeedback(undefined)}} />
      </Form.Item>
      <Form.Item label="排班日期"><Input aria-label="排班日期" type="date" value={date}
        onChange={e => {setDate(e.target.value); setFeedback(undefined)}} /></Form.Item>
      {canWrite && <Form.Item label="采用哪个分组的时区"><Select aria-label="采用哪个分组的时区" value={groupId}
        options={groups.filter(g => g.status === 'active').map(g => ({value:g.id,label:g.name + '（' + g.timezone + '）'}))}
        onChange={v => {setGroupId(v); setFeedback(undefined)}} /></Form.Item>}
      <Space wrap>
        <Button disabled={!complete || ids.length !== 1 || busy} onClick={() => void handle(false)}>查询所选员工当日时区</Button>
        {canWrite && <Button type="primary" disabled={!complete || !group || busy}
          onClick={() => void handle(true)}>从此排班日起采用</Button>}
      </Space>
    </Form>
    {feedback && <Alert showIcon type={feedback.type} message={feedback.text} style={{marginTop:8}} />}
  </Card>
}
