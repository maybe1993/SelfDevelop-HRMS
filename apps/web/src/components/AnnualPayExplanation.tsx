import { Alert, Descriptions, Space, Table } from 'antd'

interface Source { period: string; category: string; label: string; amount: string }
export interface AnnualExplanation {
  period?: string; concentrated_amount?: string; regular_monthly_base?: string; daily_monthly_base?: string
  applied_total?: string; carry_total?: string; message: string
  recovery_total?: string; recovery_remaining?: string
  annual_refund_total?: string; annual_refund_remaining?: string
  annual_refunds?: { original_period: string; amount: string; refund_after: string }[]
  recoveries?: { original_period: string; applied: string; remaining_after: string }[]
  applied?: { source: Source; applied: string }[]; outstanding?: Source[]
}
export default function AnnualPayExplanation({ value, visible = true }: { value?: AnnualExplanation | null; visible?: boolean }) {
  if (!value) return null
  if (!visible || value.concentrated_amount === '***') return <Alert type="info" message="年度金额和扣回说明已隐藏。" />
  if (value.concentrated_amount === undefined) return <Alert type="warning" message={value.message} />
  const money = (v?: string) => v === undefined ? '待核对' : `${v}元`
  const kinds: Record<string, string> = { attendance: '考勤待扣款', social_insurance: '个人社保垫付', housing_fund: '个人公积金垫付' }
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    <Alert type="info" showIcon message="年度发放与待扣款说明" description={value.message} />
    <span>日常计薪月基数用于折算日薪、时薪和加班费；本月实发金额以工资条为准。</span>
    <Descriptions size="small" bordered column={2}>
      <Descriptions.Item label="本期年度集中发放">{money(value.concentrated_amount)}</Descriptions.Item>
      <Descriptions.Item label="原待扣款本期扣回">{money(value.applied_total)}</Descriptions.Item>
      <Descriptions.Item label="本月常规工资标准">{money(value.regular_monthly_base)}</Descriptions.Item>
      <Descriptions.Item label="日常计薪月基数">{money(value.daily_monthly_base)}</Descriptions.Item>
      <Descriptions.Item label="原待扣款剩余金额">{money(value.carry_total)}</Descriptions.Item>
      {value.recovery_total !== undefined && <Descriptions.Item label="年度多发款本期扣回">{money(value.recovery_total)}</Descriptions.Item>}
      {value.recovery_remaining !== undefined && <Descriptions.Item label="年度款剩余待收">{money(value.recovery_remaining)}</Descriptions.Item>}
      {value.annual_refund_total !== undefined && <Descriptions.Item label="年度多收款本期退还">{money(value.annual_refund_total)}</Descriptions.Item>}
      {value.annual_refund_remaining !== undefined && <Descriptions.Item label="年度款剩余待退">{money(value.annual_refund_remaining)}</Descriptions.Item>}
    </Descriptions>
    <Table size="small" pagination={false} rowKey="key" dataSource={(value.applied ?? []).map((r, key) => ({ ...r.source, applied: r.applied, key }))}
      locale={{ emptyText: '本期没有列入扣回的项目' }} columns={[
        { title: '原月份', dataIndex: 'period' }, { title: '项目', render: (_, r) => kinds[r.category] ?? '待核对' },
        { title: '原说明', dataIndex: 'label' }, { title: '本期扣回（元）', dataIndex: 'applied' },
      ]} />
    {!!value.recoveries?.length && <Table size="small" pagination={false} rowKey="key" dataSource={value.recoveries.map((r, key) => ({ ...r, key }))} columns={[
      { title: '年度多发款原月份', dataIndex: 'original_period' }, { title: '本期年度扣回（元）', dataIndex: 'applied' },
      { title: '该笔剩余待收（元）', dataIndex: 'remaining_after' },
    ]} />}
    {!!value.annual_refunds?.length && <Table size="small" pagination={false} rowKey="key" dataSource={value.annual_refunds.map((r, key) => ({ ...r, key }))} columns={[
      { title: '退还对应原月份', dataIndex: 'original_period' }, { title: '本期退还（元）', dataIndex: 'amount' },
      { title: '该笔剩余待退（元）', dataIndex: 'refund_after' },
    ]} />}
    {!!value.outstanding?.length && <Table size="small" pagination={false} rowKey="key" dataSource={value.outstanding.map((r, key) => ({ ...r, key }))} columns={[
      { title: '原月份', dataIndex: 'period' }, { title: '待扣项目', render: (_, r) => kinds[r.category] ?? '待核对' },
      { title: '原说明', dataIndex: 'label' }, { title: '仍待扣回（元）', dataIndex: 'amount' },
    ]} />}
  </Space>
}
