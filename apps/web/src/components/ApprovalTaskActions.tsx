import { useRef, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Space, Typography } from 'antd'
import { portalApi, type TodoAction, type TodoItem } from '../api/portal'
import { missingStepField, StepReviewFields } from './StepReviewFields'
import { useCurrentPage } from '../utils/use-current-page'

function separateVote(item: TodoItem) {
  return (item.group_pending ?? 0) > 1 && (item.need_all_or === 'any' || item.need_all_or === 'count')
}

function Decision({item, action, close, saved}: {item: TodoItem; action: TodoAction; close: () => void; saved: () => void}) {
  const alive = useCurrentPage()
  const {message} = App.useApp()
  const pending = useRef(false)
  const [busy,setBusy] = useState(false)
  const [comment,setComment] = useState('')
  const [error,setError] = useState('')
  const [note,setNote] = useState('')
  const approve = action === 'approve'
  const fill = item.node_type === 'fill'
  const direct = action === 'reject_to_applicant'
  const missingField = approve && missingStepField(item, note)
  const voteOnly = action === 'reject' && separateVote(item)
  const title = approve ? fill ? '提交填写资料？' : '通过该申请？' : direct ? '驳回给提交人？' : voteOnly ? '本步投不同意票？' : '按流程设置退回？'
  async function submit() {
    if (pending.current || !alive() || item.can_act !== true || missingField || (direct && !comment.trim())) return
    pending.current = true; setBusy(true); setError('')
    try {
      const reply = await portalApi.actTodo(item.node_id, { action, comment: comment.trim() || undefined,
        ...(approve && note.trim() && item.field_access?.note?.mode === 'editable' ? {field_updates: {note:note.trim()}} : {}) })
      if (alive()) { message.success(reply.message); close(); saved() }
    } catch (e) { if (alive()) setError(e instanceof Error ? e.message : '办理未完成，请核对后重试。') }
    finally { pending.current = false; if (alive()) setBusy(false) }
  }
  return <Modal open title={title} okText={approve ? fill ? '提交填写' : '通过' : direct ? '驳回给提交人' : voteOnly ? '确认投票' : '确认退回'} cancelText="返回"
    confirmLoading={busy} okButtonProps={{danger:!approve, disabled:!!missingField || (direct && !comment.trim())}}
    onCancel={() => { if (!pending.current) close() }} onOk={() => void submit()}>
    <Form layout="vertical" disabled={busy}>
      {approve && <StepReviewFields item={item} note={note} onNote={setNote}/>}
      {direct && <Typography.Paragraph>整份申请将交回提交人。修改后重新提交，会从第一步开始审批。</Typography.Paragraph>}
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
    {(separateVote(item) || !item.can_reject_to_applicant || item.reject_strategy !== 'to_applicant') && <Button size="small" onClick={() => setAction('reject')}>{separateVote(item) ? '本步不同意' : item.reject_strategy === 'to_previous' ? '退回上一步' : '按流程设置退回'}</Button>}
    {item.can_reject_to_applicant && <Button size="small" danger onClick={() => setAction('reject_to_applicant')}>驳回给提交人</Button>}
    {action && <Decision key={action} item={item} action={action} close={() => setAction(undefined)} saved={saved}/>}
  </Space>
}
