import { useEffect, useState } from 'react'
import { Alert, Button, Card, Descriptions, Spin } from 'antd'
import { portalApi, type MyInsurance } from '../api/portal'
import { coverageLabels } from '../api/insurance'

export function MyInsurancePanel({ period, openPayslips }: { period: string; openPayslips: () => void }) {
  const [value, setValue] = useState<MyInsurance>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setValue(undefined); setError('')
    portalApi.insurance(period).then(row => {
      if (row.effective_month !== period || !row.coverage?.si || !row.coverage.hf) throw new Error('暂时无法核对所选月份的参保资料。')
      if (current) setValue(row)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法读取参保资料。') })
    return () => { current = false }
  }, [period, attempt])
  return <Card title="我的社保" size="small" extra={period}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(n => n + 1)}>重新读取</Button>} /> :
      !value || value.effective_month !== period ? <Spin /> : <>
        {(['si','hf'] as const).map(part => {
          const section = value.coverage[part], amount = part === 'si' ? value.si_employee : value.hf_employee
          return <Descriptions key={part} title={part === 'si' ? '五险' : '住房公积金'} size="small" column={2} bordered>
            <Descriptions.Item label="参缴情况">{coverageLabels[section.status] ?? '待核对'}</Descriptions.Item>
            {section.policy_name && <Descriptions.Item label="适用政策">{section.policy_name}</Descriptions.Item>}
            {section.declared_base != null && <Descriptions.Item label="申报基数（元）">{section.declared_base === '***' ? '已隐藏' : section.declared_base}</Descriptions.Item>}
            {section.base_used != null && <Descriptions.Item label="计算采用的基数（元）">{section.base_used === '***' ? '已隐藏' : section.base_used}</Descriptions.Item>}
            <Descriptions.Item label="预计个人缴费（元）">{amount ?? '待核对'}</Descriptions.Item>
          </Descriptions>
        })}
        <p>预计个人缴费按所选月份的参保资料计算。实际扣款请查看已发工资条。</p>
        <Button onClick={openPayslips}>查看本人工资条</Button>
      </>}
  </Card>
}
