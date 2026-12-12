import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Input, Modal, Space } from 'antd'
import { api } from '../api/client'
import { useAttendanceConfirm, useAttendanceAccess } from './AttendanceAccess'
import { ErrorState } from './States'
type Source = { verified: boolean; can_cancel: boolean; message: string; instance_id?: number; kind?: string; detail?: Record<string, string>; status?: string; cancel_reason?: string }
type Props = { recordId?: number; requestId?: number; onClose: () => void; onChanged?: () => void }
export function PublicOutingSourceModal(props: Props) {
  return <PublicRecord key={`${props.requestId}:${props.recordId}`} {...props} />
}

function PublicRecord({ recordId, requestId, onClose, onChanged }: Props) {
  const [source, setSource] = useState<Source | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const { message } = App.useApp()
  const modal = useAttendanceConfirm()
  const canWrite = useAttendanceAccess().can('write')
  const generation = useRef(0)
  const path = requestId != null ? `/v1/my/requests/${requestId}/public-outing-source` : `/v1/attendance/public-outing-records/${recordId}/source`
  const load = async () => { const current = ++generation.current; setSource(null); setError(null); try { const v = await api.get<Source>(path); if (current === generation.current) setSource(v) } catch (e) { if (current === generation.current) setError(e) } }
  useEffect(() => {
    setReason(''); void load()
    return () => { generation.current += 1 }
  }, [path])
  const cancel = () => modal.confirm({ title: '确认取消这条外出或出差记录？', content: `取消原因：${reason.trim()}。原审批记录保留。取消后请核对并重算相关日期的考勤。`, okText: '确认取消记录', cancelText: '返回', onOk: async () => {
    setBusy(true)
    try { await api.post(`/v1/attendance/public-outing-records/${recordId}/cancel`, { reason: reason.trim() }); message.success('已取消，原审批记录保留。请核对相关日期的考勤。'); await load(); onChanged?.() }
    catch (e) { message.error(e instanceof Error ? e.message : '取消失败'); throw e }
    finally { setBusy(false) }
  } })
  const d = source?.detail
  return <Modal title="外出或出差审批记录" open onCancel={onClose} footer={<Button onClick={onClose}>关闭</Button>}>
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : source ? <>
      <Alert type={source.verified ? 'info' : 'warning'} showIcon message={source.message} />
      {source.verified && <Descriptions column={1} style={{ marginTop: 16 }} items={[
        { key: 'i', label: '审批编号', children: source.instance_id },
        { key: 'k', label: '类型', children: source.kind === 'outing' ? '外出' : '出差' },
        { key: 'd', label: '原申请日期', children: source.kind === 'outing' ? d?.date : `${d?.start_date} 至 ${d?.end_date}` },
        { key: 't', label: '申报时段', children: source.kind === 'outing' ? `${d?.start_time} 至 ${d?.end_time}` : d?.time_mode === 'specified' ? `${d.start_date} ${d.start_time} 至 ${d.end_date} ${d.end_time}（申报时刻，单列分钟以日报核对为准）` : '原申请只填日期，尚未确定实际时刻' },
        { key: 'p', label: '目的地', children: d?.destination },
        { key: 's', label: '记录状态', children: source.status === 'cancelled' ? '已取消' : '已批准；单列分钟请查看日报' },
        { key: 'c', label: '取消原因', children: source.cancel_reason ?? '未取消' },
      ]} />}
      {requestId == null && recordId != null && canWrite && source.verified && source.status === 'approved' && source.can_cancel && <Space direction="vertical" style={{ width: '100%' }}><Input.TextArea aria-label="取消公出原因" placeholder="请填写取消原因，原审批不会删除" maxLength={300} value={reason} onChange={e => setReason(e.target.value)} /><Button danger disabled={!reason.trim()} loading={busy} onClick={cancel}>取消这条外出或出差记录</Button></Space>}
    </> : '正在读取审批记录…'}
  </Modal>
}
