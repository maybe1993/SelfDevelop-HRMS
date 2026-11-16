import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, InputNumber, Modal, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { ApiError } from '../api/client'
import { ErrorState } from './States'

export function OvertimeResubmitModal({ requestId, onClose, onSubmitted }: {
  requestId: number | null
  onClose: () => void
  onSubmitted: () => Promise<void>
}) {
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [original, setOriginal] = useState<{ title: string; date: string; start: string; end: string } | null>(null)
  const { message } = App.useApp()
  useEffect(() => {
    let active = true
    setReady(false); setError(null); setOriginal(null); form.resetFields()
    if (requestId == null) return
    setLoading(true)
    portalApi.requestDetail(requestId).then(value => {
      if (!active) return
      const f = value.form
      if (value.business_type !== 'overtime' || value.status !== 'rejected' ||
        typeof f.ot_date !== 'string' || typeof f.start_time !== 'string' || typeof f.end_time !== 'string' ||
        (typeof f.hours !== 'string' && typeof f.hours !== 'number')) throw new ApiError(409, { code: 'OVERTIME_RESUBMIT_UNAVAILABLE', message: '这张加班申请已不在驳回状态，或原时段无法核对；请刷新后联系HR。' })
      setOriginal({ title: String(f.title ?? ''), date: f.ot_date, start: f.start_time, end: f.end_time })
      form.setFieldsValue({ start_time: f.start_time, end_time: f.end_time, hours: String(f.hours) })
      setReady(true)
    }).catch(e => { if (active) setError(e) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [requestId, form])
  const save = async () => {
    if (requestId == null || !ready) return
    const values = await form.validateFields(); setSaving(true); setError(null)
    try {
      const result = await portalApi.resubmitRequest(requestId, { start_time: values.start_time, end_time: values.end_time, hours: String(values.hours) })
      message.success(result.message); await onSubmitted(); onClose()
    } catch (e) { setError(e) }
    finally { setSaving(false) }
  }
  return <Modal title="修改加班时段后重提" open={requestId != null} onCancel={() => { if (!saving) onClose() }} onOk={() => void save()}
    okText="确认修改并重提" cancelText="返回" confirmLoading={saving} okButtonProps={{ disabled: !ready || loading }} closable={!saving} maskClosable={!saving} keyboard={!saving}>
    {loading ? <Spin /> : null}
    {original && <p>{original.title} · 原加班日期：{original.date} · 原时段：{original.start} 至 {original.end}</p>}
    <Alert type="info" showIcon message="按原加班日期修改时段，结束时间早于开始时间表示次日。" description="须如实填写，小时数需与起止时段一致。严格缩短原时段可重提；移动或扩大时段仍检查上限，最终批准也会重新核对当前周期。申请日期和其他内容沿用原记录。" />
    <Form name="overtime-resubmit" form={form} layout="vertical" disabled={loading || saving || !ready} style={{ marginTop: 16 }}>
      <Form.Item name="start_time" label="重提开始时间" rules={[{ required: true }]}><Input type="time" /></Form.Item>
      <Form.Item name="end_time" label="重提结束时间" rules={[{ required: true }]}><Input type="time" /></Form.Item>
      <Form.Item name="hours" label="重提加班小时数" rules={[{ required: true }]}><InputNumber stringMode min="0.01" max="24" precision={2} style={{ width: '100%' }} /></Form.Item>
    </Form>
    {error ? <ErrorState error={error} /> : null}
  </Modal>
}
