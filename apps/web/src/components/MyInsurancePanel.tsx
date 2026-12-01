import { useEffect, useState } from 'react'
import { Alert, Button, Card, Descriptions, Spin } from 'antd'
import { portalApi, type MyInsurance } from '../api/portal'

export function MyInsurancePanel({ period }: { period: string }) {
  const [value, setValue] = useState<MyInsurance>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setValue(undefined); setError('')
    portalApi.insurance(period).then(row => {
      if (row.period !== period || !['covered','no_enrollment','needs_review'].includes(row.status)) throw new Error('暂时无法核对所选月份的参保资料。')
      if (current) setValue(row)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法读取参保资料。') })
    return () => { current = false }
  }, [period, attempt])
  return <Card title="我的社保" size="small" extra={period}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(n => n + 1)}>重新读取</Button>} /> :
      !value || value.period !== period ? <Spin /> : value.status === 'covered' ? <>
        <Descriptions size="small" column={2} bordered>
          <Descriptions.Item label="参保政策">{value.policy_name}</Descriptions.Item>
          <Descriptions.Item label="申报基数（元）">{value.declared_base}</Descriptions.Item>
          <Descriptions.Item label="计算采用的基数（元）">{value.base_used}</Descriptions.Item>
          <Descriptions.Item label="预计个人五险（元）">{value.si_employee}</Descriptions.Item>
          <Descriptions.Item label="预计个人公积金（元）">{value.hf_employee}</Descriptions.Item>
        </Descriptions>
        <p>按本月月底适用的参保资料估算。实际工资扣款请查看当月工资条。</p>
      </> : <p>{value.status === 'no_enrollment' ? '本月月底没有适用的本人参保记录。' : '本月的参保资料需要 HR 核对。'}</p>}
  </Card>
}
