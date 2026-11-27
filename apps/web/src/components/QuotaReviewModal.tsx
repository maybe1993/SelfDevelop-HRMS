import { useEffect, useState } from 'react'
import { Alert, App, Button, Checkbox, Descriptions, Input, Modal, Space, Table, Typography } from 'antd'
import { schedulingApi, type QuotaReview } from '../api/scheduling'

export function QuotaReviewModal({ quotaId, label, onClose, onSaved }: {
  quotaId: number; label: string; onClose: () => void; onSaved: () => void
}) {
  const [data, setData] = useState<QuotaReview | null>(null)
  const [error, setError] = useState('')
  const [days, setDays] = useState('')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [checking, setChecking] = useState(false)
  const { message } = App.useApp()
  useEffect(() => {
    let active = true
    schedulingApi.previewQuotaReview(quotaId).then(d => { if (active) setData(d) })
      .catch(e => { if (active) setError(e instanceof Error ? e.message : '读取失败') })
    return () => { active = false }
  }, [quotaId])
  const save = async () => {
    if (!data) return
    setBusy(true)
    try {
      const result = await schedulingApi.confirmQuotaReview(quotaId, {
        preview_token: data.preview_token, historical_days: days, reason,
      })
      message.success(result.message)
      onSaved()
      onClose()
    } catch (e) { setError(e instanceof Error ? e.message : '保存失败，请重新打开核对') }
    finally { setBusy(false); setChecking(false) }
  }
  return <Modal open title={`历史额度核对 · ${label}`} width={980} onCancel={busy ? undefined : onClose}
    footer={<Space><Button onClick={onClose} disabled={busy}>关闭</Button><Button type="primary"
      disabled={!data || !confirmed || !days.trim() || !reason.trim() || !!error} onClick={() => setChecking(true)}>查看确认内容</Button></Space>}>
    {error && <Alert type="error" showIcon message={error} />}
    {!data ? <Typography.Text>正在读取核对资料…</Typography.Text> : <Space direction="vertical" style={{ width: '100%' }}>
      <Alert type="warning" showIcon message="请根据旧账确认历史已用天数，系统不会按旧记录自动补扣。跨年请假需分别核对各年，不能把整张单据天数重复填入。"
        description="保存后：已用 = 本次确认的历史已用 + 新审批记录已用；发放和审批中预占不变。旧记录后来变化时需重新核对。" />
      <Descriptions size="small" column={3} items={[
        { key: 'grant', label: '已发放', children: data.granted_days },
        { key: 'used', label: '账本当前已用', children: data.used_days },
        { key: 'reserved', label: '审批中预占', children: data.reserved_days },
        { key: 'managed', label: '新审批记录已用', children: data.managed_used_days },
        { key: 'last', label: '上次确认历史已用', children: data.last_confirmed_days ?? '尚未核对' },
        { key: 'state', label: '核对状态', children: data.needs_review ? '需要核对' : '目前无待核对变化' },
      ]} />
      <Typography.Text strong>本年度涉及的旧请假记录（记录天数仅供参考，未自动重算）</Typography.Text>
      <Table size="small" rowKey="id" dataSource={data.records} pagination={{ pageSize: 5 }} columns={[
        { title: '记录编号', dataIndex: 'id' }, { title: '开始日期', dataIndex: 'start_date' },
        { title: '结束日期', dataIndex: 'end_date' },
        { title: '开始时间', render: (_, r) => `${String(Math.floor(r.start_minute / 60)).padStart(2, '0')}:${String(r.start_minute % 60).padStart(2, '0')}` },
        { title: '结束时间', render: (_, r) => `${String(Math.floor(r.end_minute / 60)).padStart(2, '0')}:${String(r.end_minute % 60).padStart(2, '0')}` },
        { title: '原记录天数', dataIndex: 'recorded_days' },
      ]} />
      <label>核对后的历史已用天数<Input aria-label="核对后的历史已用天数" value={days} onChange={e => setDays(e.target.value)} placeholder="必须明确填写，最多六位小数；确认没有历史占用时填0" /></label>
      <label>核对依据<Input.TextArea aria-label="核对依据" value={reason} maxLength={1000} onChange={e => setReason(e.target.value)} placeholder="说明查阅的旧账及跨年分摊依据" /></label>
      <Checkbox checked={confirmed} onChange={e => setConfirmed(e.target.checked)}>我已核对旧记录和账本，确认本次填写的是该年度历史已用总额</Checkbox>
      <Typography.Text strong>最近20次核对记录</Typography.Text>
      <Table size="small" rowKey="id" dataSource={data.reviews} pagination={{ pageSize: 5 }} columns={[
        { title: '时间', dataIndex: 'created_at' }, { title: '操作账号', dataIndex: 'actor_name' },
        { title: '确认历史已用', dataIndex: 'historical_days' }, { title: '原已用', dataIndex: 'before_used_days' },
        { title: '核对后已用', dataIndex: 'after_used_days' }, { title: '依据', dataIndex: 'reason' },
      ]} />
    </Space>}
    <Modal open={checking} title="确认保存历史额度核对结果" onCancel={() => setChecking(false)} confirmLoading={busy} onOk={() => void save()} okText="确认保存">
      <p>{label}，历史已用确认值：{days}天；新审批记录已用：{data?.managed_used_days}天。系统将两项合计保存为已用额度。</p>
      <p>依据：{reason}</p><p>这是账本调整操作，会保存操作人及调整前后记录。旧请假记录不会改写。</p>
    </Modal>
  </Modal>
}
