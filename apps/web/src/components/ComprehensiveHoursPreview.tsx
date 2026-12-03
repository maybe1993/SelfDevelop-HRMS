import { useRef, useState } from 'react'
import { Alert, Button, Card, Descriptions, Form, Input, Select } from 'antd'
import { api } from '../api/client'
import { formatDuration } from '../utils/attendance'
import { useCurrentPage } from '../utils/use-current-page'

type Rule = { id: number; name: string; status: string; scope_type: string; scope_values: number[] | null }
type Employee = { id: number; name: string }
type Selection = { rule_id: number; employee_id: number; month: string }
type Review = {
  start_date: string; end_date: string; status: 'ready' | 'needs_review'
  standard_minutes: number | null; actual_minutes: number | null; difference_minutes: number | null
  paid_overtime_minutes?: number | null; comp_overtime_minutes?: number | null
  remaining_excess_minutes?: number | null; issues: string[]
}

function duration(minutes: number | null | undefined) {
  if (minutes == null) return '待核对'
  return minutes === 0 ? '0 分钟' : formatDuration(Math.abs(minutes))
}

function difference(minutes: number | null) {
  if (minutes == null) return '待核对'
  if (minutes === 0) return '与标准工时相同'
  return (minutes > 0 ? '超出 ' : '不足 ') + duration(minutes)
}

export function ComprehensiveHoursPreview({ rules, employees, peopleReady }: {
  rules: Rule[]; employees: Employee[]; peopleReady: boolean
}) {
  const [form] = Form.useForm<Selection>()
  const selectedRule = Form.useWatch('rule_id', form)
  const rule = rules.find(item => item.id === selectedRule)
  const available = rule?.scope_type === 'employee'
    ? employees.filter(person => rule.scope_values?.includes(person.id)) : employees
  const serial = useRef(0)
  const current = useCurrentPage()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [review, setReview] = useState<Review | null>(null)

  function clear(changed: Partial<Selection>) {
    serial.current++
    setBusy(false)
    setError('')
    setReview(null)
    if ('rule_id' in changed) form.setFieldValue('employee_id', undefined)
  }

  async function preview(selection: Selection) {
    const request = ++serial.current
    setBusy(true)
    setError('')
    setReview(null)
    try {
      const result = await api.post<Review>(
        `/v1/attendance/settings/comprehensive-hours/${selection.rule_id}/period-preview`,
        { employee_id: selection.employee_id, month: selection.month })
      if (current() && request === serial.current) setReview(result)
    } catch (err) {
      if (current() && request === serial.current) setError(err instanceof Error ? err.message : '暂时无法核对工时，请重试。')
    } finally {
      if (current() && request === serial.current) setBusy(false)
    }
  }

  return <Card title="核对员工的周期工时" style={{ marginTop: 16 }}>
    <Form form={form} layout="vertical" onValuesChange={clear} onFinish={preview}>
      <Form.Item name="rule_id" label="综合工时方案" rules={[{ required: true, message: '请选择方案' }]}>
        <Select showSearch optionFilterProp="label" options={rules.filter(item => item.status === 'active')
          .map(item => ({ value: item.id, label: item.name }))} placeholder="选择已启用的方案" />
      </Form.Item>
      <Form.Item name="employee_id" label="核对员工" rules={[{ required: true, message: '请选择员工' }]}>
        <Select showSearch optionFilterProp="label" disabled={!rule || !peopleReady}
          options={available.map(person => ({ value: person.id, label: person.name }))} placeholder="选择员工" />
      </Form.Item>
      <Form.Item name="month" label="周期内的月份" rules={[{ required: true, message: '请选择月份' },
        { pattern: /^\d{4}-(0[1-9]|1[0-2])$/, message: '请按年和月填写，例如 2026-11' }]}>
        <Input type="month" />
      </Form.Item>
      <Button htmlType="submit" loading={busy} disabled={!peopleReady}>查看周期工时</Button>
    </Form>
    {error && <Alert style={{ marginTop: 12 }} type="error" showIcon message={error} />}
    {review && <>
      <Descriptions title={`${review.start_date} 至 ${review.end_date}`} bordered size="small"
        style={{ marginTop: 16 }} items={[
          { key: 'standard', label: '标准工时', children: duration(review.standard_minutes) },
          { key: 'actual', label: '实际工时', children: duration(review.actual_minutes) },
          { key: 'difference', label: '与标准相比', children: difference(review.difference_minutes) },
          { key: 'paid', label: '已发加班费的工时', children: duration(review.paid_overtime_minutes) },
          { key: 'comp', label: '已转调休', children: duration(review.comp_overtime_minutes) },
          { key: 'remaining', label: '尚待处理的超出工时', children: duration(review.remaining_excess_minutes) },
        ]} />
      {review.status === 'needs_review' && <Alert style={{ marginTop: 12 }} type="warning" showIcon
        message="这些资料需要核对" description={review.issues.join('。')} />}
    </>}
  </Card>
}
