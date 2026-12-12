import { Alert, Form, Input, Tag } from 'antd'
import type { TodoItem } from '../api/portal'
import { ApprovalFieldValue, approvalFieldLabel } from './ApprovalContent'

type Fields = Pick<TodoItem, 'field_access' | 'form' | 'leave_type_label' | 'proof' | 'proof_submitted'>

export function missingStepField(item: Fields, note: string) {
  return Object.entries(item.field_access ?? {}).find(([key, rule]) => {
    if (!rule.required || rule.mode === 'hidden') return false
    const value = key === 'note' && rule.mode === 'editable' ? note :
      key === 'proof_id' ? (item.proof_submitted || item.proof || null) : item.form[key]
    return value == null || (typeof value === 'string' && !value.trim())
  })?.[0]
}

export function StepReviewFields({item, note, onNote}: {item: Fields; note: string; onNote: (v: string) => void}) {
  const missing = missingStepField(item, note)
  return <>
    {Object.entries(item.field_access ?? {}).map(([key, rule], index) => {
      if (rule.mode === 'hidden') return null
      if (key === 'note' && rule.mode === 'editable') return <div key={key}>
        {item.form.note != null && <p>提交人的说明：<ApprovalFieldValue field="note" value={item.form.note}/></p>}
        <Form.Item label="本次补充说明" required={rule.required}>
          <Input.TextArea aria-label="本次补充说明" value={note} onChange={e => onNote(e.target.value)} rows={3} maxLength={2000}/>
        </Form.Item>
      </div>
      return <Form.Item key={key} label={<>{approvalFieldLabel(key,index)} <Tag>只读</Tag></>} required={rule.required}>
        {key === 'proof_id' ? <span>{item.proof ? '已提交，可在申请详情查看原件' : item.proof_submitted ? '已提交' : '待核对证明'}</span> :
          <ApprovalFieldValue field={key} value={item.form[key]} leaveName={item.leave_type_label}/>}
      </Form.Item>
    })}
    {missing && <Alert type="warning" showIcon message={missing === 'note' && item.field_access?.note?.mode === 'editable'
      ? '请填写本次补充说明。' : approvalFieldLabel(missing,0) + '是只读必填项，原申请缺少内容，请驳回给提交人补齐。'}/>}
  </>
}
