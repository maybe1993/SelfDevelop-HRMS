import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Descriptions, List, Modal, Space, Tag } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'
import { requestTypeLabel } from '../utils/request-labels'
import { useCurrentPage } from '../utils/use-current-page'
import { ApprovalFieldValue } from './ApprovalContent'

type Kind = 'notice' | 'copy' | 'approval_due' | 'unknown'
type Receipt = { id: number; kind: Kind; business_type: string; received_at: string; is_read: boolean }
type Page = { rows: Receipt[]; next_before_id: number | null }
type Detail = Receipt & { pending?: boolean; fields: { key: string; label: string; leave_type_label?: string; value: string | number | boolean }[] }
const endpoint = '/v1/my/flow-inbox'
const names = { notice: '办理提醒', copy: '抄送', approval_due: '审批超时提醒', unknown: '历史收件' }

export function FlowInbox() {
  const alive = useCurrentPage()
  const [page, setPage] = useState<Page>({ rows: [], next_before_id: null })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [detailError, setDetailError] = useState('')
  const listRequest = useRef(0)
  const detailRequest = useRef(0)

  async function load(before: number | null) {
    const ticket = ++listRequest.current
    setBusy(true); setError('')
    try {
      const result = await api.get<Page>(endpoint + (before ? '?before_id=' + before : ''))
      if (alive() && ticket === listRequest.current) setPage(prev => ({
        rows: before ? [...prev.rows, ...result.rows] : result.rows, next_before_id: result.next_before_id,
      }))
    } catch {
      if (alive() && ticket === listRequest.current) setError('收件记录暂时无法读取，请重试。')
    } finally {
      if (alive() && ticket === listRequest.current) setBusy(false)
    }
  }
  useEffect(() => { void load(null) }, [])

  async function open(id: number) {
    const ticket = ++detailRequest.current
    setSelected(id); setDetail(null); setDetailError('')
    try {
      const row = await api.get<Detail>(endpoint + '/' + id)
      if (!alive() || ticket !== detailRequest.current) return
      setDetail(row)
      if (!row.is_read) {
        await api.post(endpoint + '/' + id + '/read')
        if (alive()) setPage(prev => ({ ...prev, rows: prev.rows.map(item => item.id === id ? { ...item, is_read: true } : item) }))
      }
    } catch {
      if (alive() && ticket === detailRequest.current) {
        setDetail(null); setDetailError('这条收件记录暂时无法打开，请重试。')
      }
    }
  }
  const close = () => { ++detailRequest.current; setSelected(null); setDetail(null); setDetailError('') }
  return <Card title="通知和抄送" size="small" extra={<Button onClick={() => void load(null)} disabled={busy}>刷新</Button>}>
    {error && <Alert type="error" message={error} showIcon />}
    <List dataSource={page.rows} loading={busy} locale={{ emptyText: error ? '请刷新后查看收件记录' : '还没有收到通知或抄送' }}
      renderItem={row => <List.Item actions={[<Button key="open" onClick={() => void open(row.id)}>查看</Button>]}>
        <Space wrap><Tag>{names[row.kind]}</Tag>{requestTypeLabel(row.business_type)}申请
          <span>{dayjs(row.received_at).format('YYYY-MM-DD HH:mm')}</span>{!row.is_read && <Tag color="blue">未读</Tag>}</Space>
      </List.Item>} />
    {page.next_before_id && <Button disabled={busy} onClick={() => void load(page.next_before_id)}>查看更早的记录</Button>}
    <Modal open={selected !== null} title={detail ? names[detail.kind] : '收件详情'} onCancel={close} footer={<Button onClick={close}>关闭</Button>}>
      {detailError ? <Alert type="error" message={detailError} action={<Button onClick={() => selected && void open(selected)}>重试</Button>} /> :
        !detail ? '正在读取…' : detail.kind === 'notice' ? requestTypeLabel(detail.business_type) + '申请已到通知步骤。需要你审批的事项可在员工中心首页查看。' :
        detail.kind === 'approval_due' ? (detail.pending
          ? '这项审批已超过办理时限。请到「待我审批」核对后办理。'
          : '这项待办已结束。请在「待我审批」查看当前需要办理的事项。') :
        detail.fields.length ? <Descriptions column={1} items={detail.fields.map(f => ({ key: f.key, label: f.label,
          children: <ApprovalFieldValue field={f.key} value={f.value} leaveName={f.leave_type_label} /> }))} /> : '这条收件记录没有可供你查看的申请内容。'}
    </Modal>
  </Card>
}
