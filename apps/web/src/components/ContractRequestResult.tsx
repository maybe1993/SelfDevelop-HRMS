import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Space, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { ContractRequestFields, ContractTerms, contractActions, contractDetail } from './ContractRequestFields'

export function ContractRequestResult({ id, edit, close, saved }: { id: number; edit: boolean; close: () => void; saved: () => void }) {
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof portalApi.requestDetail>>>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { message } = App.useApp()
  const [form] = Form.useForm()
  useEffect(() => {
    let current = true
    portalApi.requestDetail(id).then(row => {
      if (row.business_type !== 'contract') throw new Error('请重新打开这份合同申请。')
      if (current) setDetail(row)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法读取合同申请。') })
    return () => { current = false }
  }, [id])
  const editing = edit && detail?.instance_id === id && detail.status === 'rejected' && detail.can_resubmit === true
  const save = async (values: Record<string, unknown>) => {
    if (!editing || busy) return
    setError(''); setBusy(true)
    try {
      const result = await portalApi.resubmitRequest(id, contractDetail(values))
      message.success(result.message); saved(); close()
    } catch (e) { setError(e instanceof Error ? e.message : '暂时无法重新提交，请再试一次。') }
    finally { setBusy(false) }
  }
  const requested = detail?.form ?? {}
  const op = contractActions[String(requested.contract_action)]
  const effect = detail?.contract_effect
  return <Modal open title={editing ? '核对合同后重新提交' : '合同申请详情'} onCancel={() => { if (!busy) close() }}
    footer={editing ? <Button type="primary" loading={busy} onClick={() => form.submit()}>重新提交合同申请</Button> : null}>
    {error && <Alert type="warning" showIcon message={error} />}
    {detail?.instance_id === id && detail.resubmit_message && <Alert type="info" message={detail.resubmit_message} />}
    {!detail && !error && <Spin />}
    {detail && <Space direction="vertical" style={{ width: '100%' }}>
      <p>{op ? '申请事项：' + op : '这份旧申请没有记录具体办理事项。'}</p>
      {typeof requested.source_contract_no === 'string' && <p>原合同编号：{requested.source_contract_no}</p>}
      {op && <ContractTerms title="提交时填写的合同内容" value={requested} />}
      {typeof requested.note === 'string' && requested.note && <p>申请说明：{requested.note}</p>}
      {effect ? <>
        <Alert type="success" message={'已办理合同' + (contractActions[effect.operation] ?? '事项')} />
        {effect.before_terms && <ContractTerms title="办理前合同" value={effect.before_terms} />}
        {effect.after_terms && <ContractTerms title="办理后合同" value={effect.after_terms} />}
      </> : <p>{detail.status === 'pending' ? '正在审批，尚未办理。' : '这份申请没有合同办理记录。'}</p>}
      {detail.timeline.filter(step => step.action === 'reject' && step.comment).map((step, i) =>
        <p key={i}>驳回说明：{step.comment}</p>)}
      {editing && <Form form={form} layout="vertical" disabled={busy} onFinish={save} initialValues={{
        contract_action: op ? requested.contract_action : undefined,
        detail: requested.note === '***' ? '' : requested.note,
      }}>
        <Alert type="info" message="请对照上次申请，核对最新合同并填写这次要办理的内容。" />
        <ContractRequestFields />
        <Form.Item name="detail" label="申请说明"><Input.TextArea maxLength={500} /></Form.Item>
      </Form>}
    </Space>}
  </Modal>
}
