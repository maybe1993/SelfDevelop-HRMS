import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Form, Input, Select, Space, Table, Typography } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'

export const READ_PAY_PERIOD = 'payroll:attendance_period_read'
export const WRITE_PAY_PERIOD = 'payroll:attendance_period_write'
const base = '/v1/payroll/attendance-periods'
const validMonth = (value: string) => /^\d{4}-(0[1-9]|1[0-2])$/.test(value)
type Options = { employees: { id: number; name: string; employee_no: string }[]; periods: { id: number; name: string }[] }
type Selection = { employee_ids: number[]; period_id: number; start_date: string; end_date: string }
type SavedPeriod = { id: number; employee_id: number; employee_name: string; period_name: string; start_date: string; end_date: string; pay_month: string }

function SavedPeriods({ month, refresh }: { month: string; refresh: number }) {
  const [rows, setRows] = useState<SavedPeriod[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, retry] = useState(0)
  useEffect(() => {
    let current = true
    setLoading(true)
    setError('')
    setRows([])
    void api.get<SavedPeriod[]>(base + '?month=' + month).then(data => {
      if (current) setRows(data)
    }).catch((e: Error) => {
      if (current) setError(e.message || '暂时无法读取这个月的安排。')
    }).finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [month, refresh, attempt])
  if (error) return <Alert type="error" showIcon message={error} action={<Button onClick={() => retry(n => n + 1)}>重新读取安排</Button>} />
  return <Table size="small" rowKey="id" loading={loading} dataSource={rows} locale={{ emptyText: '这个工资月份还没有已保存的考勤安排。' }}
    columns={[
      { title: '员工', dataIndex: 'employee_name' }, { title: '考勤周期', dataIndex: 'period_name' },
      { title: '开始日期', dataIndex: 'start_date' }, { title: '结束日期', dataIndex: 'end_date' },
      { title: '工资月份', dataIndex: 'pay_month' },
    ]} />
}

function EditPeriods({ month, onSaved }: { month: string; onSaved: (count: number) => void }) {
  const [options, setOptions] = useState<Options | null>(null)
  const [optionError, setOptionError] = useState('')
  const [attempt, retry] = useState(0)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const alive = useRef(false)
  const submitted = useRef(false)
  const [form] = Form.useForm<Selection>()
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    let current = true
    setOptionError('')
    void api.get<Options>(base + '/options').then(data => {
      if (current) setOptions(data)
    }).catch((e: Error) => {
      if (current) setOptionError(e.message || '暂时无法读取可选员工和考勤周期。')
    })
    return () => { current = false }
  }, [attempt])
  async function save(values: Selection) {
    if (!options || submitted.current) return
    submitted.current = true
    setSaving(true)
    setSaveError('')
    try {
      const result = await api.post<{ count: number }>(base, { ...values, pay_month: month })
      if (alive.current) { form.resetFields(); onSaved(result.count) }
    } catch (e) {
      if (alive.current) setSaveError(e instanceof Error ? e.message : '保存未成功，请核对所填资料后重试。')
    } finally {
      submitted.current = false
      if (alive.current) setSaving(false)
    }
  }
  if (optionError) return <Alert type="error" showIcon message={optionError} action={<Button onClick={() => retry(n => n + 1)}>重新读取员工和周期</Button>} />
  if (!options) return <Typography.Text>正在读取可选员工和考勤周期…</Typography.Text>
  return <Form form={form} layout="vertical" disabled={saving} onFinish={save}>
    <Form.Item name="employee_ids" label="适用员工" rules={[{ required: true, type: 'array', min: 1, message: '请至少选择一名员工。' }]}>
      <Select mode="multiple" showSearch optionFilterProp="label" placeholder="按姓名或工号选择员工"
        options={options.employees.map(e => ({ value: e.id, label: e.name + '（' + e.employee_no + '）' }))} />
    </Form.Item>
    <Form.Item name="period_id" label="采用的考勤周期" rules={[{ required: true, message: '请选择考勤周期。' }]}>
      <Select options={options.periods.map(p => ({ value: p.id, label: p.name }))} />
    </Form.Item>
    <Space wrap align="start">
      <Form.Item name="start_date" label="周期开始日期" rules={[{ required: true, message: '请填写完整周期的开始日期。' }]}>
        <Input type="date" />
      </Form.Item>
      <Form.Item name="end_date" label="周期结束日期" dependencies={['start_date']} rules={[
        { required: true, message: '请填写完整周期的结束日期。' },
        ({ getFieldValue }) => ({ validator(_, value) {
          return value && getFieldValue('start_date') && value < getFieldValue('start_date')
            ? Promise.reject(new Error('结束日期不能早于开始日期。')) : Promise.resolve()
        } }),
      ]}><Input type="date" /></Form.Item>
    </Space>
    {saveError && <Alert type="error" showIcon message={saveError} />}
    <Button type="primary" htmlType="submit" loading={saving}>保存员工的考勤周期</Button>
  </Form>
}

export function PayrollAttendancePeriods({ canRead, canWrite }: { canRead: boolean; canWrite: boolean }) {
  const [month, setMonth] = useState(() => dayjs().format('YYYY-MM'))
  const [refresh, setRefresh] = useState(0)
  const [confirmation, setConfirmation] = useState('')
  if (!canRead && !canWrite) return null
  return <Card title="工资采用的考勤周期" style={{ marginTop: 16 }}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Typography.Text>工资按员工和月份指定考勤周期。同一个工资月份，不同员工可以采用不同的周期。</Typography.Text>
      <label>工资月份<Input type="month" value={month} onChange={e => { setMonth(e.target.value); setConfirmation('') }} /></label>
      {!validMonth(month) && <Typography.Text>请先选择工资月份。</Typography.Text>}
      {validMonth(month) && canWrite && <>
        <Typography.Text>请选择员工，填写一个完整考勤周期的起止日期。工资锁定前可重新指定。</Typography.Text>
        <EditPeriods key={`edit-${month}`} month={month} onSaved={count => {
          setConfirmation('已为 ' + count + ' 名员工保存 ' + month + ' 的考勤周期。')
          setRefresh(n => n + 1)
        }} />
      </>}
      {confirmation && <Alert type="success" showIcon message={confirmation} />}
      {validMonth(month) && canRead && <SavedPeriods key={`saved-${month}`} month={month} refresh={refresh} />}
    </Space>
  </Card>
}
