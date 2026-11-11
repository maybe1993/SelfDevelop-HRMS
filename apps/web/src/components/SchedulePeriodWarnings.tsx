import { useEffect, useState } from 'react'
import { Alert, Button, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'
type Row = { employee_id: number; employee_name: string; employee_no: string; start_date: string; end_date: string; status: string; known_hours: string | null; threshold_hours: string | null; missing_days: number | null; issues: string[]; message: string; rule_name: string; rule_version: number | null }
export function SchedulePeriodWarnings({ start, end, refresh }: { start: string; end: string; refresh: number }) {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState<unknown>(null)
  const [loading, setLoading] = useState(true)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let live = true
    setRows([]); setError(null); setLoading(true)
    void api.get<{ items: Row[] }>(`/v1/attendance/schedule/period-warnings?start_date=${start}&end_date=${end}`)
      .then(r => { if (!Array.isArray(r.items)) throw new Error('预警资料返回不完整，请刷新核对'); if (live) setRows(r.items) })
      .catch(e => { if (live) setError(e) })
      .finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [start, end, refresh, retry])
  const warnings = rows.filter(r => r.status !== 'ok').length
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    <Alert showIcon type={warnings || error ? 'warning' : 'info'} message="周期排班工时预警"
      description={loading ? '正在核对，请稍候' : error ? '本次预警读取失败，不能认定工时未超标' : !rows.length ? '所选日期没有适用的已启用预警版本，不代表工时已核对。' : warnings ? `有${warnings}个员工周期需要核对，请查看以下原因。本表按排班安排统计净工时。` : '本次所列完整周期已核对，排班净工时未超过预警值。'} />
    {error ? <ErrorState error={error} onRetry={() => setRetry(x => x + 1)} /> : null}
    <Button size="small" loading={loading} onClick={() => setRetry(x => x + 1)}>刷新周期预警</Button>
    {!!rows.length && <Table<Row> size="small" rowKey={r => `${r.employee_id}-${r.start_date}-${r.end_date}`} dataSource={rows} pagination={{ pageSize: 10 }} columns={[
      { title: '员工', render: (_, r) => `${r.employee_name}（${r.employee_no}）` },
      { title: '完整周期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '已核对净工时', render: (_, r) => r.known_hours == null ? '暂不能确认' : `${r.known_hours} 小时` },
      { title: '预警值', render: (_, r) => r.threshold_hours == null ? '待核对' : `${r.threshold_hours} 小时` },
      { title: '结果', render: (_, r) => <Space direction="vertical"><Tag color={r.status === 'ok' ? 'green' : 'orange'}>{r.status === 'ok' ? '未超标' : r.status === 'exceeded' ? '超过预警值' : '暂不能确认'}</Tag>{r.message}{r.issues.map((v, i) => <span key={i}>{v}</span>)}</Space> },
      { title: '规则版本', render: (_, r) => `${r.rule_name}${r.rule_version ? ` · 第${r.rule_version}版` : ''}` },
    ]} />}
  </Space>
}
