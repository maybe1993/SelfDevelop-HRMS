import { Alert, Space, Table, Typography } from 'antd'
import type { PieceworkExplanation, PieceworkLine } from '../api/piecework'

export function PieceworkLines({ lines }: { lines: PieceworkLine[] }) {
  return <Table size="small" pagination={false} scroll={{ x: 760 }} rowKey="key"
    dataSource={lines.map((line, key) => ({ ...line, key }))} columns={[
      { title: '计件项目', dataIndex: 'project' }, { title: '数量', dataIndex: 'quantity' },
      { title: '单位', dataIndex: 'unit' }, { title: '单价（元）', dataIndex: 'unit_price' },
      { title: '金额（元）', dataIndex: 'amount', render: v => v ?? '保存后计算' },
      { title: '来源说明', dataIndex: 'source' },
    ]} />
}
export function PieceworkExplanationView({ value }: { value?: PieceworkExplanation | null }) {
  if (!value) return null
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    <Alert type="info" showIcon message={`已采用${value.period}计件收入 ${value.amount} 元`} description={value.message} />
    <Typography.Text>以下数量和单价已经他人审核，保留的是本次工资采用的明细。</Typography.Text>
    <PieceworkLines lines={value.lines} />
  </Space>
}
