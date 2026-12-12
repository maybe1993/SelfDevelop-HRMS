import { Alert, Space, Typography } from 'antd'
import { useMemo } from 'react'
import { isPieceworkDate, PRICE_SCOPE_LABEL, type PieceworkExplanation, type PieceworkLine } from '../api/piecework'
import { VirtualizedTable } from './VirtualizedTable'

export function PieceworkLines({ lines }: { lines: PieceworkLine[] }) {
  const rows = useMemo(() => lines.map((line, key) => ({ ...line, key })), [lines])
  const priced = lines.some(line => typeof line.price_id === 'number')
  const divided = lines.some(line => line.work_term && isPieceworkDate(line.work_term))
  const width = divided ? 920 : 760
  return <VirtualizedTable size="small" pagination={false} scroll={{ x: width }} rowKey="key"
    scrollLabel="计件明细滚动区" viewport={{ x: width, y: 360 }} dataSource={rows} columns={[
      { title: '计件项目', dataIndex: 'project' }, { title: '数量', dataIndex: 'quantity' },
      { title: '单位', dataIndex: 'unit' }, { title: '单价（元）', dataIndex: 'unit_price' },
      ...(priced ? [
        { title: '生产月份', dataIndex: 'production_month' },
        { title: '实际工作部门编号', dataIndex: 'department_id' },
        { title: '定价范围', render: (_: unknown, line: PieceworkLine) => line.price_scope ? PRICE_SCOPE_LABEL[line.price_scope] : '—' },
      ] : []),
      ...(divided ? [{ title: '本段工作开始日', dataIndex: 'work_term' }] : []),
      { title: '金额（元）', dataIndex: 'amount', render: v => v ?? '保存后计算' },
      { title: '来源说明', dataIndex: 'source' },
    ]} />
}
export function PieceworkExplanationView({ value }: { value?: PieceworkExplanation | null }) {
  if (!value) return null
  if (!value.lines.length && !value.submitted_at && !value.reviewed_at) {
    return <Alert type="info" showIcon message={`计件收入 ${value.amount} 元`} description={value.message} />
  }
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    <Alert type="info" showIcon message={`已采用${value.period}计件收入 ${value.amount} 元`} description={value.message} />
    <Typography.Text>以下数量和单价已经他人审核，保留的是本次工资采用的明细。</Typography.Text>
    <PieceworkLines lines={value.lines} />
  </Space>
}
