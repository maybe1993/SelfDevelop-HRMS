import { useEffect, useState } from 'react'
import dayjs from 'dayjs'
import { Alert, Button, Card, DatePicker, Space, Typography } from 'antd'
import { pieceworkApi, type PieceworkVersion } from '../api/piecework'
import { ApiError } from '../api/client'
import { ErrorState } from './States'
import { PieceworkLines } from './PieceworkLines'

export default function MyPieceworkPanel() {
  const [period, setPeriod] = useState(dayjs().format('YYYY-MM'))
  const [reload, setReload] = useState(0), [item, setItem] = useState<PieceworkVersion | null>(null)
  const [loading, setLoading] = useState(true), [error, setError] = useState<unknown>(null)
  useEffect(() => {
    let current = true
    setItem(null); setError(null); setLoading(true)
    pieceworkApi.mine(period).then(value => {
      if (value.period !== period || !Object.prototype.hasOwnProperty.call(value, 'item')) throw new ApiError(409, {
        code: 'PIECEWORK_REVIEW_REQUIRED', message: '本月计件资料无法核对，请重新读取。',
      })
      if (current) setItem(value.item)
    }).catch(e => { if (current) setError(e) }).finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [period, reload])
  const status = item?.status === 'approved' ? '已通过审核' : item?.status === 'rejected' ? '已退回更正' : '待他人审核'
  return <Card title="我的计件明细" size="small">
    <Space direction="vertical" style={{ width: '100%' }}>
      <Space wrap><DatePicker aria-label="我的计件月份" picker="month" allowClear={false} value={dayjs(period+'-01')}
        onChange={date => { if (date) { setItem(null); setError(null); setPeriod(date.format('YYYY-MM')) } }} />
        <Button onClick={() => setReload(v => v+1)}>刷新本人计件明细</Button></Space>
      <Typography.Text type="secondary">这里只显示本人的计件数量及审核结果，不表示工资已发放；实际工资请查看工资条。</Typography.Text>
      {loading ? <Typography.Text>正在读取本月计件资料…</Typography.Text>
        : error ? <ErrorState error={error} onRetry={() => setReload(v => v+1)} />
          : !item ? <Typography.Text>本月暂无计件明细，需要核对时请联系HR。</Typography.Text>
            : <><Alert type={item.status === 'approved' ? 'success' : 'info'} showIcon
              message={`${status}，计件合计${item.amount}元`} description={item.review?.reason ?? '审核通过后才能用于工资试算。'} />
              <PieceworkLines lines={item.lines ?? []} /></>}
    </Space>
  </Card>
}
