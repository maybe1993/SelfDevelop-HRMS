import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Space, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { LeaveProofDownload, LeaveProofField } from './LeaveProofFields'

const periodKeys = ['start_date', 'start_time', 'end_date', 'end_time'] as const
type LeaveChanges = Partial<Record<typeof periodKeys[number] | 'proof_id', string>>

export function LeaveRequestProof({ id, edit, close, saved }: {
  id: number; edit: boolean; close: () => void; saved: () => void
}) {
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof portalApi.requestDetail>>>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [replace, setReplace] = useState(false)
  const [changePeriod, setChangePeriod] = useState(false)
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const newProof = Form.useWatch('proof_id', {form, preserve:true})
  const { message } = App.useApp()
  useEffect(() => {
    let current = true
    setDetail(undefined)
    setError('')
    portalApi.requestDetail(id).then(result => {
      if (result.business_type !== 'leave' || result.instance_id !== id) throw new Error('请重新打开这份请假申请。')
      if (current) setDetail(result)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法读取这份请假申请。') })
    return () => { current = false }
  }, [id, attempt])

  const editing = edit && detail?.status === 'rejected'
  const upload = editing && (replace || (!!detail?.require_proof && !detail.proof))
  const submit = async (fields: LeaveChanges) => {
    if (!editing || busy || (upload && !fields.proof_id)) return
    setBusy(true)
    setError('')
    try {
      const changes: LeaveChanges = {}
      if (changePeriod) {
        for (const key of periodKeys) changes[key] = fields[key]
      }
      if (upload) changes.proof_id = fields.proof_id
      const res = await portalApi.resubmitRequest(id, Object.keys(changes).length ? changes : undefined)
      message.success(res.message)
      saved()
      close()
    } catch (e) {
      setError(e instanceof Error ? e.message : '请假申请未能重新提交，请再试一次。')
    } finally {
      setBusy(false)
    }
  }
  const request = detail?.form ?? {}
  const start = [request.start_date, request.start_time].filter(Boolean).join(' ')
  const end = [request.end_date, request.end_time].filter(Boolean).join(' ')
  return <Modal open title={editing ? '核对请假后重新提交' : '请假申请详情'} onCancel={() => { if (!busy) close() }}
    footer={editing ? <Button type="primary" disabled={upload && !newProof} loading={busy} onClick={() => form.submit()}>重新提交请假申请</Button> : null}>
    {error && <Alert type="warning" message={error} action={!detail && <Button onClick={() => setAttempt(n => n+1)}>重试</Button>} />}
    {!detail && !error && <Spin />}
    {detail && <Space direction="vertical">
      {start && end && <p>请假时段：{start} 至 {end}</p>}
      {typeof request.note === 'string' && request.note && <p>申请说明：{request.note}</p>}
      {detail.proof ? <LeaveProofDownload key={detail.proof.id} proof={detail.proof} /> : <p>此申请暂无可查看的请假证明。</p>}
      {editing && <Form form={form} layout="vertical" onFinish={submit}>
        <Button disabled={busy} onClick={() => setChangePeriod(value => !value)}>
          {changePeriod ? '沿用原请假时段' : '修改请假时段'}
        </Button>
        {changePeriod && <>
          <Form.Item label="开始日期" name="start_date" initialValue={request.start_date} rules={[{required:true, message:'请选择开始日期'}]}>
            <Input type="date" />
          </Form.Item>
          <Form.Item label="开始时间" name="start_time" initialValue={request.start_time ?? '00:00'} rules={[{required:true, message:'请填写开始时间'}]}>
            <Input type="time" />
          </Form.Item>
          <Form.Item label="结束日期" name="end_date" initialValue={request.end_date} rules={[{required:true, message:'请选择结束日期'}]}>
            <Input type="date" />
          </Form.Item>
          <Form.Item label="结束时间" name="end_time" initialValue={request.end_time ?? '24:00'} extra="当天结束可填 24:00。"
            rules={[{required:true, message:'请填写结束时间'}, {pattern:/^(?:[01]\d|2[0-3]):[0-5]\d$|^24:00$/, message:'请按小时和分钟填写，如 17:30。'}]}>
            <Input placeholder="17:30" />
          </Form.Item>
        </>}
        {detail.proof && detail.require_proof && <Button onClick={() => setReplace(value => !value)}>
          {replace ? '继续使用原证明' : '更换请假证明'}
        </Button>}
        {upload && <>
          {!newProof && <p>请先上传这次请假的证明。</p>}
          <LeaveProofField />
        </>}
      </Form>}
    </Space>}
  </Modal>
}
