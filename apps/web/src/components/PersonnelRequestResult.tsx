import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Spin } from 'antd'
import { portalApi } from '../api/portal'
import { PersonnelRequestFields } from './PersonnelRequestFields'
import { ResignationDateFields, resignationDateNote, resignationDateText } from './ResignationDateFields'

export interface PersonnelRequestSelection {
  id: number
  kind: 'transfer' | 'regular' | 'resign'
  intent: 'view' | 'resubmit'
}

export function PersonnelRequestResult({ id, kind, intent, onClose, onSaved }: PersonnelRequestSelection & { onClose: () => void; onSaved: () => void }) {
  const [value, setValue] = useState<Awaited<ReturnType<typeof portalApi.requestDetail>>>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { message } = App.useApp()
  const [form] = Form.useForm()

  useEffect(() => {
    let active = true
    portalApi.requestDetail(id).then(result => {
      if (!active) return
      if (result.instance_id !== id || result.business_type !== kind) throw new Error('暂时无法核对这份人事申请，请关闭后重新打开。')
      setValue(result)
    }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : '暂时无法读取这份申请。') })
    return () => { active = false }
  }, [id, kind])

  const canEdit = intent === 'resubmit' && value?.status === 'rejected' && value.can_resubmit === true
  const effect = value?.personnel_effect
  const resubmit = async () => {
    if (!canEdit || !value || busy) return
    const v = await form.validateFields().catch(() => undefined)
    if (!v) return
    setBusy(true); setError('')
    try {
      const detail: Record<string, unknown> = { note: v.note ?? '' }
      if (value.business_type === 'resign') {
        detail.last_work_date = v.last_work_date
        detail.last_pay_date = v.last_pay_date
      } else detail.effective_date = v.personnel_date
      if (value.business_type === 'transfer') {
        detail.department_id = v.personnel_department
        detail.position_id = v.personnel_position ?? null
      }
      const reply = await portalApi.resubmitRequest(id, detail)
      message.success(reply.message); onClose(); onSaved()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '暂时未能重新提交。')
    } finally { setBusy(false) }
  }

  return <Modal open title={canEdit ? '核对人事安排后重新提交' : kind === 'resign' ? '离职安排' : '人事申请生效情况'} onCancel={() => { if (!busy) onClose() }}
    footer={canEdit ? <Button type="primary" loading={busy} onClick={() => void resubmit()}>重新提交审批</Button> : null}>
    {!error && !value && <Spin />}
    {error && <Alert type="warning" showIcon message={error} />}
    {value && intent === 'resubmit' && !canEdit && <Alert type="info" showIcon message={value.resubmit_message || '这份申请当前只能查看。'} />}
    {value && (canEdit ? <Form form={form} layout="vertical" disabled={busy} initialValues={{
      personnel_date: typeof value.form.effective_date === 'string' && value.form.effective_date !== '***' ? value.form.effective_date : undefined,
      personnel_department: typeof value.form.department_id === 'number' ? value.form.department_id : undefined,
      personnel_position: typeof value.form.position_id === 'number' ? value.form.position_id : undefined,
      last_work_date: typeof value.form.last_work_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value.form.last_work_date) ? value.form.last_work_date : undefined,
      last_pay_date: typeof value.form.last_pay_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value.form.last_pay_date) ? value.form.last_pay_date : undefined,
      note: typeof value.form.note === 'string' && value.form.note !== '***' ? value.form.note : '',
    }}>
      {value.business_type === 'resign' ? <ResignationDateFields /> : <PersonnelRequestFields transfer={value.business_type === 'transfer'} />}
      <Form.Item name="note" label="说明"><Input.TextArea maxLength={500} /></Form.Item>
    </Form> : value.business_type === 'resign' ? <>
      <p>{effect ? '以下为离职办理记录中的日期。' : '以下为申请填写的日期，尚未形成离职办理记录。'}</p>
      <p>最后工作日期：{resignationDateText(effect ? effect.last_work_date : value.form.last_work_date)}</p>
      <p>最后计薪日期：{resignationDateText(effect ? effect.last_pay_date : value.form.last_pay_date)}</p>
      <Alert type={effect?.status === 'needs_review' ? 'warning' : 'info'} showIcon message={effect?.message ?? '请在原申请查看审批进度。'} />
      <p>{resignationDateNote}</p>
    </> : effect ? <>
      <p>生效日期：{effect.effective_date || '未提供'}</p>
      <Alert type={effect.status === 'needs_review' ? 'warning' : 'info'} showIcon message={effect.message} />
    </> : <p>这份申请尚无可显示的生效记录。如需了解档案变动，请联系 HR。</p>)}
  </Modal>
}
