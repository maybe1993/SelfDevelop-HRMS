import { useRef, useState } from 'react'
import { Alert, Button, Card, Descriptions, Form, Input, Select } from 'antd'
import { api } from '../api/client'
import { formatDuration } from '../utils/attendance'
import { useCurrentPage } from '../utils/use-current-page'

type Rule = { id: number; name: string; status: string; scope_type: string; scope_values: number[] | null }
type Employee = { id: number; name: string }
type Selection = { rule_id: number; employee_id: number; month: string }
type Action = 'carry' | 'settle'
type Confirmation = {
  id: number; action: Action; reason: string; actor_name: string | null; confirmed_at: string
  carry_in_minutes: number; carry_out_minutes: number; settlement_balance_minutes: number
  salary_minutes: number; salary_month: string | null; salary_included: boolean
  comp_credit_minutes: number; comp_debit_minutes: number
  start_date: string; end_date: string
}
type Review = {
  start_date: string; end_date: string; status: 'ready' | 'needs_review'
  standard_minutes: number | null; actual_minutes: number | null; difference_minutes: number | null
  paid_overtime_minutes?: number | null; comp_overtime_minutes?: number | null
  source_digest?: string; available_actions?: Action[]; carry_in_minutes?: number
  settlement_balance_minutes?: number; default_salary_month?: string | null; salary_month_locked?: boolean
  expected_salary_minutes?: number; expected_comp_debit_minutes?: number; expected_comp_credit_minutes?: number
  expected_carry_out_minutes?: number; allocation_issues?: string[]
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

function balance(minutes: number | null | undefined) {
  if (minutes == null) return '待核对'
  if (minutes === 0) return '0 分钟'
  return (minutes > 0 ? '多出 ' : '欠 ') + duration(minutes)
}

export function ComprehensiveHoursPreview({ rules, employees, peopleReady, canConfirm = false, canChooseSalaryMonth = false }: {
  rules: Rule[]; employees: Employee[]; peopleReady: boolean; canConfirm?: boolean; canChooseSalaryMonth?: boolean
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

  const [saved, setSaved] = useState<Confirmation | null>(null)
  const [action, setAction] = useState<Action>()
  const [reason, setReason] = useState('')
  const [salaryMonth, setSalaryMonth] = useState('')

  function resetConfirmation() {
    setSaved(null); setAction(undefined); setReason(''); setSalaryMonth('')
  }

  function clear(changed: Partial<Selection>) {
    serial.current++
    setBusy(false)
    setError('')
    setReview(null)
    resetConfirmation()
    if ('rule_id' in changed) form.setFieldValue('employee_id', undefined)
  }

  async function preview(selection: Selection) {
    const request = ++serial.current
    setBusy(true)
    setError('')
    setReview(null)
    resetConfirmation()
    try {
      const path = `/v1/attendance/settings/comprehensive-hours/${selection.rule_id}`
      const previous = await api.get<Confirmation | null>(
        `${path}/period-confirmation?employee_id=${selection.employee_id}&month=${selection.month}`)
      if (!current() || request !== serial.current) return
      if (previous) { setSaved(previous); return }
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

  async function confirm() {
    if (!canConfirm || busy || !reason.trim() || !action || !review?.source_digest || !review.available_actions?.includes(action)) return
    const selection = form.getFieldsValue()
    const request = ++serial.current
    setBusy(true); setError('')
    try {
      const record = await api.post<Confirmation>(
        `/v1/attendance/settings/comprehensive-hours/${selection.rule_id}/period-confirm`,
        { employee_id: selection.employee_id, month: selection.month, source_digest: review.source_digest,
          action, reason: reason.trim(), ...(action === 'settle' && review.expected_salary_minutes && canChooseSalaryMonth && salaryMonth ? { salary_month: salaryMonth } : {}) })
      if (current() && request === serial.current) { setSaved(record); setReview(null) }
    } catch (err) {
      if (current() && request === serial.current) {
        setError(err instanceof Error ? err.message : '暂时无法确认，请重新查看周期工时。')
        setReview(null)
      }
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
    {saved && <Descriptions title={`${saved.start_date} 至 ${saved.end_date} · 已确认`} size="small" bordered items={[
      { key: 'action', label: '处理方式', children: saved.action === 'carry' ? '结转到下期' : '按方案结清' },
      { key: 'in', label: '上期结转', children: balance(saved.carry_in_minutes) },
      { key: 'net', label: '抵扣上期后的工时', children: balance(saved.settlement_balance_minutes) },
      { key: 'debit', label: '本次扣除调休', children: duration(saved.comp_debit_minutes) },
      { key: 'credit', label: '本次增加调休', children: duration(saved.comp_credit_minutes) },
      { key: 'salary', label: '交给薪资专员的工时', children: saved.salary_minutes ? `${duration(saved.salary_minutes)}（${saved.salary_month}，${saved.salary_included ? '已计入锁定工资' : '待工资核算'}）` : '0 分钟' },
      { key: 'out', label: '转入下期', children: balance(saved.carry_out_minutes) },
      { key: 'by', label: '确认人', children: saved.actor_name },
      { key: 'when', label: '确认时间', children: new Date(saved.confirmed_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) },
      { key: 'why', label: '处理说明', children: saved.reason },
    ]} />}
    {review && <>
      <Descriptions title={`${review.start_date} 至 ${review.end_date}`} bordered size="small"
        style={{ marginTop: 16 }} items={[
          { key: 'standard', label: '标准工时', children: duration(review.standard_minutes) },
          { key: 'actual', label: '实际工时', children: duration(review.actual_minutes) },
          { key: 'difference', label: '与标准相比', children: difference(review.difference_minutes) },
          { key: 'paid', label: '已计入锁定工资的加班工时', children: duration(review.paid_overtime_minutes) },
          { key: 'comp', label: '已转调休', children: duration(review.comp_overtime_minutes) },
          { key: 'remaining', label: '尚待处理的超出工时', children: duration(review.remaining_excess_minutes) },
        ]} />
      {review.settlement_balance_minutes != null && <p>上期结转：{balance(review.carry_in_minutes ?? 0)}。抵扣上期后：{balance(review.settlement_balance_minutes)}。</p>}
      {review.allocation_issues?.map(issue => <Alert key={issue} type="warning" showIcon message={issue} />)}
      {canConfirm && review.status === 'ready' && !!review.available_actions?.length && <Form layout="vertical">
        <Form.Item label="本期工时怎样处理"><Select aria-label="本期工时怎样处理" placeholder="选择处理方式" value={action}
          onChange={setAction} options={review.available_actions.map(value => ({ value, label: value === 'carry' ? '结转到下期' : '按员工方案结清' }))} /></Form.Item>
        {action === 'carry' && <p>将按抵扣后的工时转入下期：{balance(review.settlement_balance_minutes ?? null)}。</p>}
        {action === 'settle' && <>
          <p>本次扣除调休 {duration(review.expected_comp_debit_minutes)}，增加调休 {duration(review.expected_comp_credit_minutes)}。
            交给薪资专员 {duration(review.expected_salary_minutes)}，转入下期：{balance(review.expected_carry_out_minutes ?? null)}。</p>
          {!!review.expected_salary_minutes && <Form.Item label={`对应工资月份：${review.default_salary_month ?? '待核对'}${review.salary_month_locked ? '（已锁定）' : ''}`}>
            {canChooseSalaryMonth && <Input aria-label="另选工资月份" type="month" value={salaryMonth} onChange={e => setSalaryMonth(e.target.value)} />}
          </Form.Item>}
        </>}
        <Form.Item label="处理说明"><Input.TextArea aria-label="处理说明" maxLength={300} value={reason} onChange={e => setReason(e.target.value)} /></Form.Item>
        <Button type="primary" loading={busy} disabled={!action || !reason.trim()} onClick={() => void confirm()}>确认本期处理结果</Button>
      </Form>}
      {review.status === 'needs_review' && <Alert style={{ marginTop: 12 }} type="warning" showIcon
        message="这些资料需要核对" description={review.issues.join('。')} />}
    </>}
  </Card>
}
