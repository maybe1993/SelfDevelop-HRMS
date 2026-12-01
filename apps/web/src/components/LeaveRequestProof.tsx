import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Modal, Space, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { LeaveProofDownload, LeaveProofField } from './LeaveProofFields'

export function LeaveRequestProof({ id, edit, close, saved }: {
  id: number; edit: boolean; close: () => void; saved: () => void
}) {
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof portalApi.requestDetail>>>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [replace, setReplace] = useState(false)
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
  const submit = async (fields: { proof_id?: string }) => {
    if (!editing || busy || (upload && !fields.proof_id)) return
    setBusy(true)
    setError('')
    try {
      const res = await portalApi.resubmitRequest(id, upload ? { proof_id: fields.proof_id } : undefined)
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
        <p>重新提交沿用原申请的假别和时段。</p>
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
