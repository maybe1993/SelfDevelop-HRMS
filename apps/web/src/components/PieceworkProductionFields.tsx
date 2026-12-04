import { useEffect, useState } from 'react'
import { Form, Select, Space, Typography, type FormInstance } from 'antd'
import { pieceworkApi, type ProductionOptions } from '../api/piecework'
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
  return <Space wrap align="start">
    {loaded?.error ? <ErrorState error={loaded.error} onRetry={() => setRetry(n => n + 1)} /> : null}
    {crossMonth ? <Form.Item name={[name, 'production_month']} label="实际生产月份"
      rules={[{ required: true, message: '跨自然月时请选择实际生产月份' }]}>
      <Select style={{ width: 150 }} disabled={disabled} options={months.map(value => ({ value, label: value }))}
        onChange={() => form.setFieldValue(['lines', name, 'department_id'], undefined)} />
    </Form.Item> : months[0] && <Typography.Text>生产月份 {months[0]}</Typography.Text>}
    <Form.Item name={[name, 'department_id']} label="实际工作部门"
      rules={[{ required: true, message: '请选择实际工作部门' }]}>
      <Select style={{ width: 190 }} disabled={disabled || !employee || !options || (crossMonth && !month)}
        loading={!!employee && !options && (!crossMonth || !!confirmedMonth) && !loaded?.error} placeholder="选择实际工作部门"
        options={(options?.items ?? []).map(d => ({ value: d.id, label: d.name }))} />
    </Form.Item>
    {!!options && !options.items.length && <Typography.Text>本期没有可核对的实际工作部门。</Typography.Text>}
  </Space>
}
