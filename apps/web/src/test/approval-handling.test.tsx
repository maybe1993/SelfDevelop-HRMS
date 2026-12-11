import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { api, ApiError, type CurrentUser } from '../api/client'
import { handlingActions, handlingApi, handlingPermission, needsAssignee, type HandlingAction, type HandlingDetail } from '../api/approval-handling'
import ApprovalHandlingPage from '../pages/ApprovalHandlingPage'
import { AppShell } from '../components/AppShell'

const user = (permissions: string[], is_super = false): CurrentUser => ({
  user_id: 9, username: '测试管理员', roles: ['custom'], permissions, employee_id: 4, is_super,
})
const initial: HandlingDetail = {
  id: 12, business_type: 'leave', title: '隔离请假', applicant_name: '申请员工', status: 'pending',
  submitted_at: '2026-12-02T04:00:00Z', form: { days: '2' },
  pending_nodes: [{ id: 8, node_key: 'manager', name: '主管审批', assignee_id: null, allowed_actions: [] }],
  can_act: true, timeline: [],
}
afterEach(() => { cleanup(); vi.restoreAllMocks() })
function fixture(allowed: HandlingAction[]) {
  let item: HandlingDetail = { ...initial, pending_nodes: [{ ...initial.pending_nodes[0], allowed_actions: allowed }] }
  vi.spyOn(handlingApi, 'list').mockImplementation(async (_page, status) =>
    ({ total: status && status !== item.status ? 0 : 1, items: status && status !== item.status ? [] : [item] }))
  vi.spyOn(handlingApi, 'detail').mockImplementation(async () => item)
  vi.spyOn(handlingApi, 'assignees').mockResolvedValue({ items: [{ id: 32, name: '可选审批人' }] })
  vi.spyOn(handlingApi, 'act').mockImplementation(async (_id, _node, body) => {
    const delegated = needsAssignee(body.action)
    const nextState = delegated ? 'pending' : body.action === 'approve' ? 'approved' : 'rejected'
    const currentPerson = body.action === 'add_after' ? {} : { assignee_id: 32, assignee_name: '可选审批人' }
    const next = delegated ? [{ ...item.pending_nodes[0], id: 18, ...currentPerson }] : []
    item = { ...item, status: nextState, pending_nodes: next, timeline: [{
      action: delegated ? body.action : 'admin_' + body.action, actor_name: '主管', comment: body.reason, node_name: '主管审批', at: '2026-12-02T04:02:00Z',
      ...(body.target_user_id ? { target_name: '可选审批人' } : {}),
    }] }
    return { instance_id: 12, status: item.status, message: '已办理申请' }
  })
}
async function open(who = user([handlingPermission])) {
  render(<ApprovalHandlingPage user={who} />)
  const title = await screen.findByText('隔离请假', {}, {timeout:15000})
  const row = title.closest('tr')
  if (!row) throw new Error('审批列表缺少对应的申请行')
  fireEvent.click(within(row).getByRole('button', { name: /查\s*看/ }))
  await screen.findByText('主管审批 · 等待管理员处理')
}
it('只有流程查看和设计权限时，页面与菜单都不开放管理员办理', async () => {
  fixture([])
  const who = user(['flow:read', 'flow:write'])
  render(<MemoryRouter><AppShell user={who} onLogout={() => {}}><ApprovalHandlingPage user={who}/></AppShell></MemoryRouter>)
  expect(screen.queryByRole('link', { name: '管理员办理审批' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /查\s*看/ })).not.toBeInTheDocument()
  expect(handlingApi.list).not.toHaveBeenCalled()
})
it('超级管理员按服务器返回的待办操作办理，已结束单据只留记录', async () => {
  fixture(['approve'])
  await open(user([], true))
  expect(screen.queryByRole('button', { name: '转交' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /批\s*准/ }))
  const confirm = screen.getByRole('button', { name: '确认批准' })
  expect(confirm).toBeDisabled()
  fireEvent.change(screen.getByLabelText('办理原因'), { target: { value: ' 资料已复核 ' } })
  fireEvent.click(confirm)
  await screen.findByText('说明：资料已复核')
  expect(handlingApi.act).toHaveBeenCalledWith(12, 8, { action: 'approve', reason: '资料已复核' })
  expect(handlingApi.detail).toHaveBeenCalledTimes(2)
  expect(screen.queryByRole('button', { name: /批\s*准/ })).not.toBeInTheDocument()
  expect(handlingApi.assignees).not.toHaveBeenCalled()
})
it.each(['reject', 'return', 'transfer', 'add_before', 'add_after'] as const)('%s办理记录保留原因与所选人员', async action => {
  fixture([action])
  await open()
  const label = handlingActions[action]
  fireEvent.click(screen.getByRole('button', { name: label === '转交' ? /转\s*交/ : label }))
  if (action === 'return') {
    await waitFor(() => {
      expect(screen.getByText('按这次申请实际走过的流程，交给上一步的审批人重新审批。上一步有并行审批时，各相关步骤都要重审。没有可退回的审批步骤时，退给申请人修改后重新提交。原审批记录会保留。')).toBeVisible()
    }, { timeout: 10000 })
  }
  const confirm = screen.getByRole('button', { name: '确认' + label })
  expect(confirm).toBeDisabled()
  fireEvent.change(screen.getByLabelText('办理原因'), { target: { value: '核对本步骤' } })
  if (needsAssignee(action)) {
    expect(confirm).toBeDisabled()
    await waitFor(() => expect(handlingApi.assignees).toHaveBeenCalledWith(12))
    const select = screen.getByRole('combobox', { name: action === 'transfer' ? '接手人员' : '加签人员' })
    fireEvent.mouseDown(select)
    fireEvent.click(await screen.findByText('可选审批人'))
  }
  fireEvent.click(confirm)
  await screen.findByText('说明：核对本步骤')
  expect(handlingApi.act).toHaveBeenCalledWith(12, 8, {
    action, reason: '核对本步骤', ...(needsAssignee(action) ? { target_user_id: 32 } : {}),
  })
  if (needsAssignee(action)) {
    expect(screen.getByText('交给：可选审批人')).toBeVisible()
    expect(screen.getByText(action === 'add_after' ? '主管审批 · 等待管理员处理' : '主管审批 · 可选审批人')).toBeVisible()
  }
  else expect(handlingApi.assignees).not.toHaveBeenCalled()
}, 120000)
it('资料被隐藏且不允许办理时，详情仅显示允许查看的内容和记录', async () => {
  fixture([])
  vi.mocked(handlingApi.detail).mockResolvedValue({ ...initial, can_act: false, content_hidden: true,
    pending_nodes: [{ ...initial.pending_nodes[0], allowed_actions: ['approve'] }],
    form: {}, review_message: '部分资料按角色设置隐藏', timeline: [] })
  await open()
  const drawer = screen.getByRole('dialog', { name: '申请详情与办理记录' })
  expect(within(drawer).getByText('部分资料按角色设置隐藏')).toBeVisible()
  expect(within(drawer).queryByRole('button', { name: /批\s*准|驳回|退回重办|前加签/ })).not.toBeInTheDocument()
  expect(handlingApi.act).not.toHaveBeenCalled()
})

it('办理前待办已变更时读取最新记录，旧按钮不再可用', async () => {
  fixture(['approve'])
  vi.mocked(handlingApi.act).mockRejectedValue(new ApiError(409, { code: 'TASK_CHANGED', message: '待办已由他人办理。' }))
  await open()
  fireEvent.click(screen.getByRole('button', { name: /批\s*准/ }))
  fireEvent.change(screen.getByLabelText('办理原因'), { target: { value: '已核对' } })
  vi.mocked(handlingApi.detail).mockResolvedValue({ ...initial, status: 'approved', pending_nodes: [], timeline: [
    { actor_name: '其他审批人', action: 'approve', comment: '主管已办理' },
  ] })
  fireEvent.click(screen.getByRole('button', { name: '确认批准' }))
  await screen.findByText('说明：主管已办理')
  expect(handlingApi.act).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('button', { name: /批\s*准/ })).not.toBeInTheDocument()
})

it('勾选等待管理员处理后按专属范围重新查询，取消后恢复审批中列表', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [], total: 0 } as never)
  render(<ApprovalHandlingPage user={user([handlingPermission])} />)
  const filter = screen.getByLabelText('只看等待管理员处理的申请')
  await waitFor(() => expect(get).toHaveBeenCalledWith('/v1/flow/handling?page=1&page_size=20&status=pending'))
  fireEvent.click(filter)
  await waitFor(() => expect(get).toHaveBeenLastCalledWith('/v1/flow/handling?page=1&page_size=20&status=pending&unassigned_only=true'))
  expect(filter).toBeChecked()
  fireEvent.click(filter)
  await waitFor(() => expect(get).toHaveBeenLastCalledWith('/v1/flow/handling?page=1&page_size=20&status=pending'))
})
