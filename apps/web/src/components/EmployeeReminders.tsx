import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, List, Space, Tag } from 'antd'
import { api } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'

type Reminder = { id: number; kind: string; remind_on: string; message: string; read_at: string | null }
type Page = { rows: Reminder[]; next_before_id: number | null }
const endpoint = '/v1/my/reminders'

export function EmployeeReminders() {
  const alive = useCurrentPage()
  const [page, setPage] = useState<Page>({ rows: [], next_before_id: null })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const sequence = useRef(0)

  async function load(before: number | null) {
    const ticket = ++sequence.current
    setBusy(true)
    setError('')
    try {
      const result = await api.get<Page>(endpoint + (before ? '?before_id=' + before : ''))
      if (alive() && ticket === sequence.current) setPage(previous => ({
        rows: before ? [...previous.rows, ...result.rows] : result.rows,
        next_before_id: result.next_before_id,
      }))
    } catch {
      if (alive() && ticket === sequence.current) setError('暂时无法读取提醒，请重试。')
    } finally {
      if (alive() && ticket === sequence.current) setBusy(false)
    }
  }
  useEffect(() => { void load(null) }, [])

  async function markRead(id: number) {
    setBusy(true)
    setError('')
    try {
      const result = await api.post<{ read_at: string }>(endpoint + '/' + id + '/read')
      if (alive()) setPage(previous => ({
        ...previous, rows: previous.rows.map(item => item.id === id ? { ...item, read_at: result.read_at } : item),
      }))
    } catch {
      if (alive()) setError('暂时未能标为已读，请重试。')
    } finally {
      if (alive()) setBusy(false)
    }
  }

  return <Card title="我的提醒" size="small" extra={<Button disabled={busy} onClick={() => void load(null)}>刷新</Button>}>
    {error && <Alert type="warning" message={error} showIcon />}
    <List loading={busy} dataSource={page.rows} locale={{ emptyText: error ? '请刷新后查看提醒' : '还没有收到提醒' }}
      renderItem={item => <List.Item actions={item.read_at ? [] : [
        <Button key="read" disabled={busy} onClick={() => void markRead(item.id)}>标为已读</Button>,
      ]}>
        <List.Item.Meta title={<Space wrap>
          {item.kind === 'training' ? '培训开课提醒' : item.kind === 'missing_punch' ? '考勤缺卡提醒' : '工作提醒'}
          <span>{item.remind_on}</span><Tag color={item.read_at ? undefined : 'blue'}>{item.read_at ? '已读' : '未读'}</Tag>
        </Space>} description={item.message} />
      </List.Item>} />
    {page.next_before_id && <Button disabled={busy} onClick={() => void load(page.next_before_id)}>查看更早的提醒</Button>}
  </Card>
}
