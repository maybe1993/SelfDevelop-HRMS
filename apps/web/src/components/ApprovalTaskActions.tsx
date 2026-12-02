import { useRef, useState } from 'react'
import { Alert, App, Button, Radio, Form, Input, InputNumber, Modal, Select, Space, Tag, Typography } from 'antd'
import { portalApi, type FieldChanges, type TodoAction, type TodoItem } from '../api/portal'
import { ApprovalFieldValue, approvalFieldLabel } from './ApprovalContent'
import { useCurrentPage } from '../utils/use-current-page'

const textFields = new Set(['note', 'remark', 'destination', 'contract_no'])
const decimalFields = new Set(['new_amount', 'hours'])
const intFields = new Set(['probation_months'])
const boolFields = new Set(['correct_existing'])
const dateFields = new Set(['date','work_date','out_date','ot_date','start_date','end_date','effective_date','signed_date','last_work_date','last_pay_date'])
const timeFields = new Set(['time','out_time','start_time','end_time'])
const choices: Record<string, Record<string,string>> = {
  salary_kind: { monthly:'月薪', annual:'年薪' }, ot_kind: { workday:'工作日', restday:'休息日', holiday:'法定节假日' },
  punch_type: { punch_in:'上班卡', punch_out:'下班卡' }, contract_type: { fixed_term:'固定期限', open_ended:'无固定期限' },
}
function fieldOptions(item: TodoItem, key: string) {
  return item.field_options?.[key] ?? (choices[key] ? Object.entries(choices[key]).map(([value,label]) => ({value,label})) : undefined)
}
function canEdit(item: TodoItem, key: string) {
  if (item.field_access?.[key]?.mode !== 'editable') return false
  if (item.business_type === 'leave' && ['days','start_date','end_date','start_time','end_time'].includes(key)) return false
  return textFields.has(key) || decimalFields.has(key) || intFields.has(key) || boolFields.has(key)
    || dateFields.has(key) || timeFields.has(key) || !!fieldOptions(item, key)?.length
}
function EditValue({ item, field, value, change }: { item: TodoItem; field: string; value: unknown; change: (v: FieldChanges[string]) => void }) {
  const label = approvalFieldLabel(field,0)
  const options = fieldOptions(item, field)
  if (options?.length) return <Select aria-label={label} options={options} value={value as string | number | undefined}
    onChange={change} showSearch optionFilterProp="label" placeholder="请选择" />
  if (boolFields.has(field)) return <Radio.Group aria-label={label} value={typeof value === 'boolean' ? value : undefined}
    onChange={e => change(e.target.value)}><Radio value={true}>是</Radio><Radio value={false}>否</Radio></Radio.Group>
  if (intFields.has(field)) return <InputNumber aria-label={label} precision={0} value={value == null ? null : Number(value)}
    onChange={change} />
  if (decimalFields.has(field)) return <InputNumber stringMode aria-label={label} value={value == null ? null : String(value)} onChange={change}/>
  if (dateFields.has(field)) return <Input aria-label={label} type="date" value={String(value ?? '')} onChange={e => change(e.target.value)}/>
  if (timeFields.has(field)) return <Input aria-label={label} placeholder={field === 'end_time' ? '例如 18:00 或 24:00' : '例如 09:30'}
    value={String(value ?? '')} onChange={e => change(e.target.value)}/>
  return <Input.TextArea aria-label={label} value={String(value ?? '')} rows={2} onChange={e => change(e.target.value)}/>
}
const missing = (value: unknown) => value === undefined || value === null || (typeof value === 'string' && !value.trim())

function Decision({item, action, close, saved}: {item: TodoItem; action: TodoAction; close: () => void; saved: () => void}) {
  const alive = useCurrentPage()
  const {message} = App.useApp()
  const pending = useRef(false)
  const [busy,setBusy] = useState(false)
  const [comment,setComment] = useState('')
  const [error,setError] = useState('')
  const [updates,setUpdates] = useState<FieldChanges>({})
  const approve = action === 'approve'
  const fill = item.node_type === 'fill'
  const direct = action === 'reject_to_applicant'
  const form = item.form ?? {}
  const fields = Object.entries(item.field_access ?? {}).filter(([, rule]) => rule.mode !== 'hidden')
  const valueOf = (key: string) => Object.hasOwn(updates,key) ? updates[key] : form[key]
  const missingField = approve && fields.find(([key,rule]) => rule.required && missing(valueOf(key)))
  const title = approve ? fill ? '提交填写资料？' : '通过该申请？' : direct ? '驳回给提交人？' : '按流程设置退回？'
  async function submit() {
    if (pending.current || !alive() || item.can_act !== true || missingField || (direct && !comment.trim())) return
    const changes = Object.fromEntries(Object.entries(updates).filter(([key,v]) => canEdit(item,key) && v !== form[key]))
    pending.current = true; setBusy(true); setError('')
    try {
      const reply = await portalApi.actTodo(item.node_id, { action, comment: comment.trim() || undefined,
        ...(approve && Object.keys(changes).length ? {field_updates: changes} : {}) })
      if (alive()) { message.success(reply.message); close(); saved() }
    } catch (e) { if (alive()) setError(e instanceof Error ? e.message : '办理未完成，请核对后重试。') }
    finally { pending.current = false; if (alive()) setBusy(false) }
  }
  return <Modal open title={title} okText={approve ? fill ? '提交填写' : '通过' : direct ? '驳回给提交人' : '确认退回'} cancelText="返回"
    confirmLoading={busy} okButtonProps={{danger:!approve, disabled:!!missingField || (direct && !comment.trim())}}
    onCancel={() => { if (!pending.current) close() }} onOk={() => void submit()}>
    <Form layout="vertical" disabled={busy}>
      {approve && fields.map(([key, rule], index) => {
        const label = approvalFieldLabel(key,index)
        const writable = canEdit(item,key)
        return <Form.Item key={key} label={<>{label} <Tag color={writable ? 'blue' : undefined}>{writable ? '可填写' : '只读'}</Tag></>} required={rule.required}>
          {writable ? <EditValue item={item} field={key} value={valueOf(key)} change={v => setUpdates(prev => ({...prev, [key]:v}))}/> :
            key === 'proof_id' ? <span>{item.proof ? '已上传，可在申请详情查看证明' : '待核对证明'}</span> :
            key === 'contract_id' ? <span>{form.source_contract_no ? '合同编号 ' + form.source_contract_no : '原合同请从申请记录核对'}</span> :
            <ApprovalFieldValue field={key} value={form[key]} />}
        </Form.Item>
      })}
      {approve && missingField && <Alert showIcon type="warning" message={approvalFieldLabel(missingField[0],0) +
        (canEdit(item,missingField[0]) ? '为必填，请补齐后提交。' : '是只读必填项，原申请缺少内容，请退回补齐。')} />}
      {direct && <Typography.Paragraph>提交人收到驳回原因后，可修改申请再提交。</Typography.Paragraph>}
      <Form.Item label={direct ? '驳回原因' : '办理说明'} required={direct}>
        <Input.TextArea aria-label={direct ? '驳回原因' : '办理说明'} rows={2} maxLength={500} value={comment} onChange={e => setComment(e.target.value)} />
      </Form.Item>
      {error && <Alert type="error" message={error}/>}
    </Form>
  </Modal>
}
export function ApprovalTaskActions({item, saved}: {item: TodoItem; saved: () => void}) {
  const [action, setAction] = useState<TodoAction>()
  if (item.can_act !== true) return null
  return <Space size={4} wrap>
    <Button size="small" type="primary" onClick={() => setAction('approve')}>{item.node_type === 'fill' ? '填写资料' : '通过'}</Button>
    {item.reject_strategy !== 'to_applicant' && <Button size="small" onClick={() => setAction('reject')}>{item.reject_strategy === 'to_previous' ? '退回上一步' : '按流程设置退回'}</Button>}
    <Button size="small" danger onClick={() => setAction('reject_to_applicant')}>驳回给提交人</Button>
    {action && <Decision key={action} item={item} action={action} close={() => setAction(undefined)} saved={saved}/>}
  </Space>
}
