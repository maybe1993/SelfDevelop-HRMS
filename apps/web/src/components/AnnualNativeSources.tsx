import { useEffect, useState } from 'react'
import { Alert, Button, Card, InputNumber, Space, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import { loadNativeSources, sourceMoney, sourceMonth, type NativeSources, type NativeWage } from '../api/annual-opening-sources'
import { useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'

export function OriginalItems({ wage }: { wage: NativeWage }) {
  return <Space direction="vertical" style={{ width: '100%' }}>
    {wage.issues.map(issue => <Alert key={issue.code} type="warning" showIcon message={issue.message} />)}
    <Typography.Text>{wage.message}</Typography.Text>
    <Table size="small" rowKey="item_id" dataSource={wage.items} pagination={false} locale={{ emptyText: '请先补齐这份工资的原始明细，再核对年度款' }} columns={[
      { title: '原工资项目', dataIndex: 'name' }, { title: '项目类别', dataIndex: 'item_type_label' },
      { title: '原金额（元）', render: (_, row) => sourceMoney(row.amount) },
      { title: '核对提示', render: (_, row) => <Space direction="vertical" size={0}>
        {row.is_annual_candidate && <Tag color="blue">年度款待核对</Tag>}
        {row.needs_original_detail && <Tag color="orange">请补原工资明细</Tag>}
        <span>{row.message}</span>
      </Space> },
    ]} />
    {!!wage.adjustments.length && <>
      <Typography.Text strong>这份工资的调整记录</Typography.Text>
      <Table size="small" rowKey="id" pagination={false} dataSource={wage.adjustments} columns={[
        { title: '调整类别', dataIndex: 'adjust_type_label' }, { title: '调整金额（元）', render: (_, row) => sourceMoney(row.amount) },
        { title: '调整单记录的个税变化（元）', render: (_, row) => sourceMoney(row.tax_effect) }, { title: '状态', dataIndex: 'status_label' },
      ]} />
    </>}
    {!!wage.annual_adoptions.length && <>
      <Alert type="info" showIcon message="这份工资已有年度核算记录，请先核对，接续时不要重复计算。" />
      <Table size="small" rowKey="record_id" pagination={false} dataSource={wage.annual_adoptions} columns={[
        { title: '对应工资月份', render: (_, row) => row.period ? sourceMonth(row.period) : '待核对' },
        { title: '当时核算的年度款（元）', render: (_, row) => sourceMoney(row.concentrated_amount) },
        { title: '核对结果', render: (_, row) => row.snapshot_matches ? '与这份工资一致' : row.message },
      ]} />
    </>}
  </Space>
}

export default function AnnualNativeSources({ employee }: { employee: number }) {
  const access = useRoleAccess()
  const allowed = access.can('payroll:read') && access.canView('payroll:view_amount', 'payroll')
  const [year, setYear] = useState(dayjs().year()), [reload, setReload] = useState(0)
  const [result, setResult] = useState<NativeSources>(), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  useEffect(() => {
    let current = true
    setResult(undefined); setError(null); setLoading(allowed)
    if (allowed) loadNativeSources(employee, year).then(value => { if (current) setResult(value) }, e => { if (current) setError(e) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [employee, year, reload, allowed])
  if (!allowed) return <Alert type="info" showIcon message="当前账号不能查看工资金额。如需核对原工资，请联系管理员开通相应权限。" />
  const data = result?.employee_id === employee && result.year === year ? result : undefined
  return <Card title="原工资只读查看">
    <Alert type="info" showIcon message="按接续月份查看已锁定的原工资。请逐份核对有没有年度款；没有的也要核对清楚。本页仅供查看。" />
    <Space wrap style={{ margin: '12px 0' }}>
      <span>核对年份</span><InputNumber aria-label="原工资核对年份" value={year} min={1900} max={9998} precision={0}
        onChange={value => { if (value !== null && Number.isInteger(value) && value >= 1900 && value <= 9998) { setResult(undefined); setYear(value) } }} />
      <Button disabled={loading} onClick={() => { setResult(undefined); setReload(value => value + 1) }}>刷新原工资</Button>
    </Space>
    {loading && <p role="status">正在查询原工资，请稍候…</p>}
    {error != null && <ErrorState error={error} onRetry={() => { setResult(undefined); setReload(value => value + 1) }} />}
    {data && <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Typography.Text>接续月份：{sourceMonth(data.opening.through_period)}；期初填写的已发年度款：{sourceMoney(data.opening.paid_annual)}元。</Typography.Text>
      <Alert type={data.status === 'NEEDS_REVIEW' ? 'warning' : 'info'} showIcon message={data.message} />
      {data.months.map(month => <Card key={month.period} size="small" title={`${sourceMonth(month.period)}原工资`}>
        <Table<NativeWage> rowKey="detail_id" dataSource={month.wages} pagination={{ pageSize: 10 }} scroll={{ x: 1000 }} columns={[
          { title: '原工资单号', dataIndex: 'detail_id' }, { title: '状态', dataIndex: 'status_label' },
          { title: '应发（元）', render: (_, row) => sourceMoney(row.gross_pay) },
          { title: '原个税（元）', render: (_, row) => sourceMoney(row.original_tax.income_tax) },
          { title: '原个人社保（元）', render: (_, row) => sourceMoney(row.original_tax.si_employee) },
          { title: '原个人公积金（元）', render: (_, row) => sourceMoney(row.original_tax.hf_employee) },
          { title: '原实发（元）', render: (_, row) => sourceMoney(row.net_pay) },
          { title: '待核对年度款（元）', render: (_, row) => sourceMoney(row.candidate_annual_amount) },
        ]} expandable={{ expandedRowRender: row => <OriginalItems wage={row} />,
          expandIcon: ({ expanded, onExpand, record }) => <Button type="link" aria-label={`${expanded ? '收起' : '查看'}工资单${record.detail_id}原项目`}
            onClick={event => onExpand(record, event)}>{expanded ? '收起原项目' : '查看原项目'}</Button> }} />
      </Card>)}
      {!!data.excluded_wages.length && <Alert type="info" showIcon message="以下工资暂不能用于核对已发年度款" description={
        data.excluded_wages.map(row => <div key={row.detail_id}>{sourceMonth(row.period)}，工资单{row.detail_id}：{row.message}</div>)} />}
    </Space>}
  </Card>
}
