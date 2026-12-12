import { useEffect, useState } from 'react'
import { Form, Select, Space, Typography, type FormInstance } from 'antd'
import { pieceworkApi, pieceworkDepartments, pieceworkWorkTerms, type ProductionOptions } from '../api/piecework'
import { ErrorState } from './States'

export function PieceworkProductionFields({ form, name, employee, period, base, active, disabled }: {
  form: FormInstance
  name: number
  employee?: number
  period: string
  base?: ProductionOptions
  active: boolean
  disabled: boolean
}) {
  const month = Form.useWatch(['lines', name, 'production_month'], { form, preserve: true }) as string | undefined
  const workTerm = Form.useWatch(['lines', name, 'work_term'], { form, preserve: true }) as string | undefined
  const [response, setResponse] = useState<{ key: string; data?: ProductionOptions; error?: unknown }>()
  const [retry, setRetry] = useState(0)
  const key = JSON.stringify([employee, period, month, retry])
  const months = base?.production_months ?? []
  const crossMonth = months.length > 1
  const confirmedMonth = crossMonth && month && months.includes(month) ? month : undefined

  useEffect(() => {
    if (!active || !employee || !confirmedMonth) { setResponse(undefined); return }
    let current = true
    void pieceworkApi.priceOptions(employee, period, confirmedMonth).then(
      data => { if (current) setResponse({ key, data }) },
      error => { if (current) setResponse({ key, error }) },
    )
    return () => { current = false }
  }, [active, employee, period, confirmedMonth, key])

  const loaded = active && response?.key === key ? response : undefined
  const options = crossMonth ? loaded?.data : base
  const terms = pieceworkWorkTerms(options, month)
  const term = terms.find(t => t.start === workTerm)
  const mustSelectTerm = terms.length > 0
  const departments = mustSelectTerm && !term ? [] : pieceworkDepartments(options, term)
  const clearDepartment = () => form.setFieldValue(['lines', name, 'department_id'], undefined)
  return <Space wrap align="start">
    {loaded?.error ? <ErrorState error={loaded.error} onRetry={() => setRetry(n => n + 1)} /> : null}
    {!!months.length && <Form.Item name={[name, 'production_month']} label="实际生产月份"
      rules={[{ required: true, message: '请选择实际生产月份' }]}>
      <Select style={{ width: 150 }} disabled={disabled} placeholder="选择实际生产月份"
        options={months.map(value => ({ value, label: value }))}
        onChange={() => { form.setFieldValue(['lines', name, 'work_term'], undefined); clearDepartment() }} />
    </Form.Item>}
    {mustSelectTerm && <Form.Item name={[name, 'work_term']} label="任职工作日期"
      rules={[{ required: true, message: '请选择这一条产量对应的工作日期范围' }]}>
      <Select style={{ width: 240 }} disabled={disabled} placeholder="选择本段工作日期" onChange={clearDepartment}
        options={terms.map(({ start, end }) => ({ value: start, label: `${start} 至 ${end}` }))} />
    </Form.Item>}
    <Form.Item name={[name, 'department_id']} label="实际工作部门"
      rules={[{ required: true, message: '请选择实际工作部门' }]}>
      <Select style={{ width: 190 }} disabled={disabled || !employee || !options || !month || (mustSelectTerm && !term)}
        loading={!!employee && !options && (!crossMonth || !!confirmedMonth) && !loaded?.error} placeholder="选择实际工作部门"
        options={departments.map(d => ({ value: d.id, label: d.name }))} />
    </Form.Item>
    {!!options && (!mustSelectTerm || term) && !departments.length && <Typography.Text>{mustSelectTerm ? '这段工作日期内没有可核对的实际工作部门。' : '本期没有可核对的实际工作部门。'}</Typography.Text>}
  </Space>
}
