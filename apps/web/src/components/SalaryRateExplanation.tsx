import { Alert, Table } from 'antd'

export interface SalaryRateBasis {
  segments: { start: string; end: string; monthly: string | number; workdays: number | string }[]
  workdays: number | string
  weighted_monthly: string | number
}
export function SalaryRateExplanation({ value, visible = true }: { value?: SalaryRateBasis | null; visible?: boolean }) {
  if (!value || !visible) return null
  if (!Array.isArray(value.segments) || !value.segments.length) return <Alert type="warning" message="本期月薪的分段资料需要薪资经办核对。" />
  return <section>
    <h4>本期月薪分段计算</h4>
    <p>按各段生效的月薪和计入的工作日折算。本期共 {value.workdays} 个工作日，折算月薪为 {value.weighted_monthly} 元。</p>
    <Table size="small" rowKey="start" dataSource={value.segments} pagination={false} columns={[
      { title: '开始日期', dataIndex: 'start' }, { title: '结束日期', dataIndex: 'end' },
      { title: '该段月薪（元）', dataIndex: 'monthly' }, { title: '计入工作日', dataIndex: 'workdays' },
    ]} />
  </section>
}
