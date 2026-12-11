import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Checkbox, Descriptions, Drawer, Form, Input, List, Select, Space, Table, Tag, Typography } from 'antd'
import { ApiError, type CurrentUser } from '../api/client'
import {
  handlingActions, handlingApi, handlingPermission, needsAssignee, type HandlingAction,
  type HandlingAssignee, type HandlingCase, type HandlingDetail, type HandlingTask,
} from '../api/approval-handling'
import { missingStepField, StepReviewFields } from '../components/StepReviewFields'
import { ApprovalContent } from '../components/ApprovalContent'
import { RoleAccessProvider, RoleButton, RoleModal } from '../components/RoleAccess'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'
import { requestTitle } from '../utils/request-labels'
import { useCurrentPage } from '../utils/use-current-page'

const states: Record<string, string> = {
  pending: '审批中', approved: '已批准', rejected: '已驳回', withdrawn: '已撤回', terminated: '已终止',
}
const actions: Record<string, string> = {
  ...handlingActions, admin_approve: '管理员批准', admin_reject: '管理员驳回', admin_return: '管理员退回重办',
  sign_approve: '已同意，交下一位加签人员', await_admin: '等待管理员处理',
  return_previous: '退回上一步', return_applicant: '退回发起人', review_again: '重新审批',
  step_note: '补充说明', submit: '提交申请', resubmit: '重新提交', withdraw: '撤回申请', terminate: '终止申请',
  urge: '催办', route_guard: '流程暂停核对', auto_approve: '自动通过', empty_approver: '核对审批人', cc: '抄送', notify: '通知', fill: '填写资料',
}
const explain: Record<HandlingAction, string> = {
  approve: '按当前步骤同意这份申请。', reject: '将这份申请驳回给发起人。',
  return: '按这次申请实际走过的流程，交给上一步的审批人重新审批。上一步有并行审批时，各相关步骤都要重审。没有可退回的审批步骤时，退给申请人修改后重新提交。原审批记录会保留。',
  transfer: '由所选人员接替这一项待办。',
  add_before: '所选人员先审批，通过后再由原审批人办理。',
  add_after: '原审批人先办理，通过后再由所选人员审批。',
}
function timeText(value?: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '时间待核对' : date.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}
function holder(task: HandlingTask) {
  return task.assignee_id == null ? '等待管理员处理' : task.assignee_name || '审批人姓名待核对'
}
const knownAction = (value: string): value is HandlingAction => Object.prototype.hasOwnProperty.call(handlingActions, value)
type Selection = { task: HandlingTask; action: HandlingAction }

function ActionForm({ detail, selection: { task, action }, close, saved, changed }: {
  detail: HandlingDetail; selection: Selection; close: () => void; saved: (message: string) => void; changed: (message: string) => void
}) {
  const alive = useCurrentPage()
  const pending = useRef(false)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const fields = { ...task, form: task.form ?? {} }
  const [reason, setReason] = useState('')
  const [target, setTarget] = useState<number>()
  const [people, setPeople] = useState<HandlingAssignee[]>([])
  const [loadingPeople, setLoadingPeople] = useState(needsAssignee(action))
  const [peopleError, setPeopleError] = useState<unknown>()
  const [error, setError] = useState('')
  const loadPeople = useCallback(async () => {
    setLoadingPeople(true); setPeopleError(undefined); setPeople([]); setTarget(undefined)
    try {
      const result = await handlingApi.assignees(detail.id)
      if (alive()) setPeople(result.items)
    } catch (e) { if (alive()) setPeopleError(e) }
    finally { if (alive()) setLoadingPeople(false) }
  }, [alive, detail.id])
  useEffect(() => { if (needsAssignee(action)) void loadPeople() }, [action, loadPeople])

  const ready = !(action === 'approve' && missingStepField(fields,note)) && !!reason.trim() && reason.trim().length <= 500 && (!needsAssignee(action) || people.some(person => person.id === target))
  async function submit() {
    if (!ready || pending.current || !alive()) return
    pending.current = true; setBusy(true); setError('')
    try {
      const result = await handlingApi.act(detail.id, task.id, {
        action, reason: reason.trim(),
        ...(action === 'approve' && fields.field_access?.note?.mode === 'editable' && note.trim() ? {field_updates:{note:note.trim()}} : {}), ...(needsAssignee(action) ? { target_user_id: target } : {}),
      })
      if (alive()) saved(result.message)
    } catch (e) {
      if (!alive()) return
      const text = e instanceof Error ? e.message : '办理未完成，请重试。'
      if (e instanceof ApiError && [403, 404, 409].includes(e.status)) changed(text)
      else setError(text)
    } finally { pending.current = false; if (alive()) setBusy(false) }
  }
  return <RoleModal open title={handlingActions[action]} okText={'确认' + handlingActions[action]} cancelText="返回"
    confirmLoading={busy} okButtonProps={{ disabled: !ready || busy }} cancelButtonProps={{ disabled: busy }}
    onCancel={() => { if (!pending.current) close() }} onOk={() => void submit()}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Typography.Text strong>{requestTitle(detail.business_type, detail.title)} · {task.name}</Typography.Text>
      {action === 'approve' && <StepReviewFields item={fields} note={note} onNote={setNote}/>}
      <span>申请人：{detail.applicant_name || '姓名待核对'}。当前审批人：{holder(task)}。</span>
      <span>{explain[action]}</span>
      <Form layout="vertical" disabled={busy}>
        {needsAssignee(action) && <Form.Item label={action === 'transfer' ? '接手人员' : '加签人员'} required>
          {peopleError ? <ErrorState error={peopleError} onRetry={() => void loadPeople()} /> :
            <Select aria-label={action === 'transfer' ? '接手人员' : '加签人员'} value={target} loading={loadingPeople} disabled={busy || loadingPeople}
              showSearch optionFilterProp="label" placeholder="选择人员" onChange={setTarget}
              options={people.map(person => ({ value: person.id, label: person.name }))} notFoundContent="没有可选人员" />}
        </Form.Item>}
        <Form.Item label="办理原因" required>
          <Input.TextArea aria-label="办理原因" rows={3} maxLength={500} showCount value={reason} onChange={e => setReason(e.target.value)} />
        </Form.Item>
      </Form>
      {error && <Alert type="error" showIcon message={error} />}
    </Space>
  </RoleModal>
}

function CaseDrawer({ id, close, refreshList }: { id: number; close: () => void; refreshList: () => void }) {
  const alive = useCurrentPage()
  const { message } = App.useApp()
  const ticket = useRef(0)
  const [detail, setDetail] = useState<HandlingDetail>()
  const [error, setError] = useState<unknown>()
  const [selection, setSelection] = useState<Selection>()
  const load = useCallback(async () => {
    const current = ++ticket.current
    setDetail(undefined); setError(undefined); setSelection(undefined)
    try {
      const result = await handlingApi.detail(id)
      if (alive() && ticket.current === current) setDetail(result)
    } catch (e) { if (alive() && ticket.current === current) setError(e) }
  }, [alive, id])
  useEffect(() => { void load() }, [load])
  function refresh() { void load(); refreshList() }
  return <Drawer title="申请详情与办理记录" open width={660} onClose={() => { if (!selection) close() }}>
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : !detail ? <LoadingSkeleton /> :
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Descriptions title={requestTitle(detail.business_type, detail.title)} column={1} size="small" items={[
          { key: 'person', label: '申请人', children: detail.applicant_name || '姓名待核对' },
          { key: 'date', label: '提交时间', children: timeText(detail.submitted_at) },
          { key: 'status', label: '当前状态', children: states[detail.status] || '状态待核对' },
        ]} />
        <ApprovalContent item={detail} />
        {detail.pending_nodes.length > 0 && <Card title="待办步骤" size="small">
          <List dataSource={detail.pending_nodes} renderItem={task => <List.Item>
            <Space direction="vertical">
              <Typography.Text strong>{task.name} · {holder(task)}</Typography.Text>
              {task.form && <ApprovalContent item={{...task, business_type:detail.business_type, form:task.form}}/>}
              {detail.status === 'pending' && detail.can_act !== false && <Space wrap>
                {(task.allowed_actions ?? []).filter(knownAction).map(action => <RoleButton size="small" key={action}
                  onClick={() => setSelection({ task, action })}>{handlingActions[action]}</RoleButton>)}
              </Space>}
            </Space>
          </List.Item>} />
        </Card>}
        <Card title="办理记录" size="small"><List dataSource={detail.timeline} locale={{ emptyText: '暂无办理记录' }}
          renderItem={entry => <List.Item><Space direction="vertical" size={2}>
            <span>{entry.actor_name || '操作人姓名待核对'} · {actions[entry.action] || '办理记录'}{entry.node_name ? ' · ' + entry.node_name : ''}</span>
            {entry.target_name && <span>交给：{entry.target_name}</span>}
            {entry.comment && <span>说明：{entry.comment}</span>}
            <Typography.Text type="secondary">{timeText(entry.at)}</Typography.Text>
          </Space></List.Item>} /></Card>
        {selection && <ActionForm key={selection.task.id + '-' + selection.action} detail={detail} selection={selection}
          close={() => setSelection(undefined)} saved={text => { message.success(text); refresh() }} changed={text => { message.warning(text); refresh() }} />}
      </Space>}
  </Drawer>
}

function HandlingContent() {
  const alive = useCurrentPage()
  const [filter, setFilter] = useState('pending')
  const [unassignedOnly, setUnassignedOnly] = useState(false)
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<number>()
  const ticket = useRef(0)
  const [list, setList] = useState<{ items: HandlingCase[]; total: number }>()
  const [error, setError] = useState<unknown>()
  const load = useCallback(async () => {
    const current = ++ticket.current
    setError(undefined); setList(undefined)
    try {
      const result = await handlingApi.list(page, filter, unassignedOnly)
      if (!alive() || ticket.current !== current) return
      if (!result.items.length && page > 1 && result.total <= (page - 1) * 20) setPage(Math.max(1, Math.ceil(result.total / 20)))
      else setList(result)
    } catch (e) { if (alive() && ticket.current === current) setError(e) }
  }, [alive, page, filter, unassignedOnly])
  useEffect(() => { void load() }, [load])
  return <>
    <PageHeader title="管理员办理审批" description="查看管理范围内的申请，选择具体待办步骤进行处理。" />
    <Card title="申请列表" extra={<Space wrap>
      <Checkbox checked={unassignedOnly} onChange={event => {
        setPage(1); setUnassignedOnly(event.target.checked)
        if (event.target.checked) setFilter('pending')
      }}>只看等待管理员处理的申请</Checkbox>
      <Select aria-label="申请状态" disabled={unassignedOnly} value={filter}
      options={[{ value: '', label: '全部状态' }, ...Object.entries(states).map(([value, label]) => ({ value, label }))]}
      onChange={value => { setPage(1); setFilter(value) }} /><Button onClick={() => void load()}>刷新</Button></Space>}>
      {error ? <ErrorState error={error} onRetry={() => void load()} /> : <Table rowKey="id" size="small"
        loading={!list} dataSource={list?.items ?? []} scroll={{ x: 700 }} locale={{ emptyText: '当前范围内没有符合条件的申请' }}
        pagination={{ current: page, total: list?.total ?? 0, pageSize: 20, showSizeChanger: false, onChange: setPage }}
        columns={[
          { title: '申请', key: 'title', render: (_, item) => requestTitle(item.business_type, item.title) },
          { title: '申请人', dataIndex: 'applicant_name', render: name => name || '姓名待核对' },
          { title: '状态', dataIndex: 'status', render: state => <Tag>{states[state] || '状态待核对'}</Tag> },
          { title: '当前审批人', key: 'holders', render: (_, item) => item.pending_nodes.map(holder).join('、') || '—' },
          { title: '提交时间', dataIndex: 'submitted_at', render: timeText },
          { title: '操作', key: 'open', fixed: 'right', width: 80, render: (_, item) => <RoleButton size="small" onClick={() => setSelected(item.id)}>查看</RoleButton> },
        ]} />}
    </Card>
    {selected !== undefined && <CaseDrawer key={selected} id={selected} close={() => setSelected(undefined)} refreshList={() => void load()} />}
  </>
}
export default function ApprovalHandlingPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission={handlingPermission} read={handlingPermission}><HandlingContent /></RoleAccessProvider>
}
