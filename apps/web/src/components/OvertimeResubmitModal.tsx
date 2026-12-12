import { useEffect, useState } from 'react'
import { Alert, App, Form, Input, InputNumber, Modal, Select, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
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
  const [original, setOriginal] = useState<{ title: string; date: string; kind?: string; start: string; end: string } | null>(null)
  const { message } = App.useApp()
  useEffect(() => {
    let active = true
    setReady(false); setError(null); setOriginal(null); form.resetFields()
    if (requestId == null) return
    setLoading(true)
    portalApi.requestDetail(requestId).then(value => {
      if (!active) return
      const f = value.form
      if (value.instance_id !== requestId || value.business_type !== 'overtime' || value.status !== 'rejected' ||
        typeof f.ot_date !== 'string' || typeof f.start_time !== 'string' || typeof f.end_time !== 'string' ||
        (typeof f.hours !== 'string' && typeof f.hours !== 'number')) throw new ApiError(409, { code: 'OVERTIME_RESUBMIT_UNAVAILABLE', message: '这张加班申请已不在驳回状态，或原时段无法核对；请刷新后联系HR。' })
      setOriginal({ title: String(f.title ?? ''), date: f.ot_date, kind: typeof f.ot_kind === 'string' ? f.ot_kind : undefined, start: f.start_time, end: f.end_time })
      form.setFieldsValue({ ot_date: f.ot_date, ot_kind: f.ot_kind, start_time: f.start_time, end_time: f.end_time, hours: String(f.hours) })
      setReady(true)
    }).catch(e => { if (active) setError(e) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [requestId, form])
  const save = async () => {
    if (requestId == null || !ready || saving || !original) return
    setSaving(true); setError(null)
    try {
      const values = await form.validateFields()
      const result = await portalApi.resubmitRequest(requestId, {
        ...(values.ot_date !== original.date ? {ot_date:values.ot_date} : {}),
        ...(values.ot_kind && values.ot_kind !== original.kind ? {ot_kind:values.ot_kind} : {}),
        start_time: values.start_time, end_time: values.end_time, hours: String(values.hours) })
      message.success(result.message); await onSubmitted(); onClose()
    } catch (e) { if (!(e && typeof e === 'object' && 'errorFields' in e)) setError(e) }
    finally { setSaving(false) }
  }
  const needsReadback = ready && (!(error instanceof ApiError) || isWriteResultUnconfirmed(error))
  const errorTitle = !ready ? '暂时无法读取原申请'
    : needsReadback ? '暂时无法确认是否已重新提交' : '加班申请未能重新提交'
  return <Modal title="修改加班时段后重提" open={requestId != null} onCancel={() => { if (!saving) onClose() }} onOk={() => void save()}
    okText="确认修改并重提" cancelText="返回" confirmLoading={saving} okButtonProps={{ disabled: !ready || loading }} closable={!saving} maskClosable={!saving} keyboard={!saving}>
    {loading ? <Spin /> : null}
    {original && <p>{original.title} · 原加班日期：{original.date} · 原时段：{original.start} 至 {original.end}</p>}
    <Alert type="info" showIcon message="请核对加班日期、类型和起止时间。结束时间早于开始时间表示次日。" description="小时数需与起止时间一致。更改日期、移动或延长时段时，系统会重新核对加班上限。" />
    <Form name="overtime-resubmit" form={form} layout="vertical" disabled={loading || saving || !ready} style={{ marginTop: 16 }}>
      <Form.Item name="ot_date" label="重提加班日期" rules={[{required:true, message:'请选择加班日期'}]}><Input type="date"/></Form.Item>
      <Form.Item name="ot_kind" label="加班类型"><Select options={[
        {value:'workday',label:'工作日加班'},{value:'restday',label:'休息日加班'},{value:'holiday',label:'法定节假日加班'},
      ]}/></Form.Item>
      <Form.Item name="start_time" label="重提开始时间" rules={[{ required: true }]}><Input type="time" /></Form.Item>
      <Form.Item name="end_time" label="重提结束时间" rules={[{ required: true }]}><Input type="time" /></Form.Item>
      <Form.Item name="hours" label="重提加班小时数" rules={[{ required: true }]}><InputNumber stringMode min="0.01" max="24" precision={2} style={{ width: '100%' }} /></Form.Item>
    </Form>
    {error ? <ErrorState
      title={errorTitle}
      error={needsReadback ? null : error}
      fallbackMessage={needsReadback ? '请到「我的申请」核对，确认未提交后再重试。' : '请关闭后重试。'}
    /> : null}
  </Modal>
}
