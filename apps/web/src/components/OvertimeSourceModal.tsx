import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Input, Modal, Space } from 'antd'
import { api } from '../api/client'
import { useAttendanceConfirm, useAttendanceAccess } from './AttendanceAccess'
import { ErrorState } from './States'
type Source = { verified: boolean; can_cancel: boolean; message: string; instance_id?: number; source_id?: string; detail?: Record<string, string>; status?: string; end_date?: string; cancel_reason?: string }
type Props = { id: number; onClose: () => void; onChanged: () => void }
export function OvertimeSourceModal(props: Props) {
  return <OvertimeRecord key={props.id} {...props} />
}

function OvertimeRecord({ id, onClose, onChanged }: Props) {
  const [source, setSource] = useState<Source | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const { message } = App.useApp()
  const modal = useAttendanceConfirm()
  const canWrite = useAttendanceAccess().can('write')
  const generation = useRef(0)
  const load = async () => {
    const current = ++generation.current
    setSource(null)
    setError(null)
    try {
      const record = await api.get<Source>(`/v1/attendance/overtime-records/${id}/source`)
      if (current === generation.current) setSource(record)
    } catch (e) {
      if (current === generation.current) setError(e)
    }
  }
  useEffect(() => {
    void load()
    return () => { generation.current += 1 }
  }, [id])
  const cancel = () => modal.confirm({ title: '确认取消这条已批准的加班记录？', content: `取消原因：${reason.trim()}。原审批保留，相关考勤需重新核对。`, okText: '确认取消记录', cancelText: '返回', onOk: async () => {
    setBusy(true)
    try { await api.post(`/v1/attendance/overtime-records/${id}/cancel`, { reason: reason.trim() }); message.success('已取消加班，原审批记录保留。请重新核对当天考勤。'); await load(); onChanged() }
    catch (e) { message.error(e instanceof Error ? e.message : '取消失败'); throw e }
    finally { setBusy(false) }
  } })
  return <Modal title="加班审批来源" open onCancel={onClose} footer={<Button onClick={onClose}>关闭</Button>}>
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : source ? <>
      <Alert type={source.verified ? 'info' : 'warning'} showIcon message={source.message} />
      {source.verified && <Descriptions column={1} style={{ marginTop: 16 }} items={[
        { key: 'i', label: '审批编号', children: source.instance_id },
        { key: 'd', label: '申请日期', children: source.detail?.ot_date },
        { key: 'end', label: '结束日期', children: source.end_date ?? source.detail?.ot_date },
        { key: 't', label: '申请时段', children: `${source.detail?.start_time} 至 ${source.detail?.end_time}` },
        { key: 'h', label: '申请小时数', children: source.detail?.hours },
        { key: 's', label: '记录状态', children: source.status === 'cancelled' ? '已取消' : '已批准' },
        { key: 'c', label: '取消原因', children: source.cancel_reason ?? '未取消' },
      ]} />}
      {canWrite && source.verified && source.status === 'approved' && source.can_cancel && <Space direction="vertical" style={{ width: '100%' }}><Input.TextArea aria-label="取消加班原因" placeholder="请填写取消原因，原审批不会删除" maxLength={300} value={reason} onChange={e => setReason(e.target.value)} /><Button danger disabled={!reason.trim()} loading={busy} onClick={cancel}>取消这条加班记录</Button></Space>}
    </> : '正在读取审批来源…'}
  </Modal>
}
