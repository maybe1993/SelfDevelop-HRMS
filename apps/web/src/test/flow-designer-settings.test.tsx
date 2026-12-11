import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import FlowConfigPage from '../pages/FlowConfigPage'
import { editedNode, editorNodes, nodeFields, saveDefinition, type FlowDefinition, type FlowNode } from '../utils/flow-designer-form'
import { FlowConditionInput } from '../components/FlowConditionInput'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('保存时保留原表单、流程设置和旧版步骤', () => {
  const raw = { config: { auto_pass_same_person: true }, fields: [{ id: 'reason' }],
    nodes: [{ key: 'review', type: 'approve', name: '主管', assignee_id: 9 }] } as unknown as FlowDefinition
  const edited = editorNodes(raw)
  expect(edited[0].id).toBe('review')
  expect(saveDefinition(raw, edited)).toEqual(raw)
})
it.each(['fill', 'approval', 'cc_or'])('保存%s步骤时保留编号、职位和原设置', type => {
  const prior = { id: 'old', type, name: '原名', form_fields: ['note'], approver_rule: { type: 'position', position_id: 1 } }
  const updated = editedNode({ ...nodeFields(prior), name: '新名', approver_position: 7 }, prior)
  expect(updated).toMatchObject({ ...prior, name: '新名', approver_rule: { type: 'position', position_id: 7 } })
})

it('节点改为通知或关闭提醒时移除原审批超时设置', () => {
  const prior = { id: 'review', type: 'approval', name: '审批', due_reminder: {
    after_minutes: 60, interval_minutes: 30, max_count: 2,
  } }
  expect(editedNode({ ...nodeFields(prior), type: 'notify' }, prior)).not.toHaveProperty('due_reminder')
  expect(editedNode({ ...nodeFields(prior), due_reminder_enabled: false }, prior)).not.toHaveProperty('due_reminder')
})

it('管理员从画布设置审批节点超时提醒，草稿只保存三项提醒设置', async () => {
  const path = '/v1/flow/templates/4'
  const definition = { config: { routing_version: 2 }, nodes: [{ id: 'review', type: 'approval',
    name: '部门审批', approver_rule: { type: 'direct_manager' } }] }
  const record = { id: 4, name: '演示审批', status: 'draft', business_type_label: '请假', definition,
    draft_token: 'a'.repeat(64), condition_fields: [], versions: [{ published: false }] }
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === path) return record as never
    if (url === '/v1/flow/templates') return [record] as never
    if (url === '/v1/flow/designer-options') return { users: [], roles: [], positions: [] } as never
    return [] as never
  })
  const save = vi.spyOn(api, 'put').mockResolvedValue({} as never)
  render(<FlowConfigPage user={{ user_id: 1, username: '配置', roles: ['custom'], permissions: ['flow:read', 'flow:write'] } as CurrentUser} />)
  fireEvent.click(await screen.findByRole('button', { name: /设\s*计/ }))
  const card = await screen.findByLabelText('部门审批')
  fireEvent.click(within(card).getByLabelText('编辑部门审批'))
  const settings = within(await screen.findByLabelText('步骤设置'))
  fireEvent.click(settings.getByRole('checkbox', { name: '超时后提醒当前审批人' }))
  for (const [label, value] of [['办理时限（分钟）', '60'], ['提醒间隔（分钟）', '30'], ['最多提醒次数', '2']]) {
    fireEvent.change(settings.getByLabelText(label), { target: { value } })
  }
  expect(settings.getByText(/审批结果由审批人决定/)).toBeInTheDocument()
  fireEvent.click(settings.getByRole('button', { name: /确\s*定/ }))
  const saveDraft = screen.getByRole('button', { name: '保存草稿' })
  await waitFor(() => expect(saveDraft).toBeEnabled(), { timeout: 30000 })
  fireEvent.click(saveDraft)
  await waitFor(() => expect(save).toHaveBeenCalledWith(path, expect.objectContaining({ definition: {
    ...definition, nodes: [expect.objectContaining({ due_reminder: { after_minutes: 60, interval_minutes: 30, max_count: 2 } })],
  } })), { timeout: 30000 })
}, 120000)
it('编辑旧二选一分支时保留不成立去向和原条件资料', () => {
  const prior = { id: 'if', type: 'condition', name: '判断', condition: { expr: 'days > 2', label: '原标准' },
    branches: { true: ['a'], false: ['b'], parallel: false } }
  const updated = editedNode({ ...nodeFields(prior), branch_cases: [{ expr: 'days > 4', targets: ['a'] }] }, prior)
  expect(updated).toEqual({ ...prior, condition: { ...prior.condition, expr: 'days > 4' } })
})
it('编辑多分支保留同时办理，各条路线分别保存', () => {
  const prior: FlowNode = { id: 'if', type: 'condition', name: '判断', branches: {
    cases: [{ expr: 'days > 2', targets: ['a'] }], else: ['b'], parallel: true } }
  const updated = editedNode({ ...nodeFields(prior), branch_else: ['c'] }, prior)
  expect(updated.branches).toEqual({ ...prior.branches, else: ['c'] })
  const firstOnly = editedNode({ ...nodeFields(prior), branch_parallel: false }, prior)
  expect(firstOnly.branches).toEqual({ ...prior.branches, parallel: false })
  const both = editedNode({ ...nodeFields(firstOnly), branch_parallel: true }, firstOnly)
  expect(both.branches).toEqual(prior.branches)
})
it('原有复杂公式原样显示，修改数字时保留分组', () => {
  const change = vi.fn()
  const fields = [{ value: 'days', label: '请假天数' }]
  const view = render(<FlowConditionInput fields={fields} value="special_value > 20" onChange={change} />)
  expect(screen.getByLabelText('条件公式')).toHaveValue('special_value > 20')
  expect(change).not.toHaveBeenCalled()
  view.unmount()
  render(<FlowConditionInput fields={fields} value={'(days > 2 and days < 12) or (days + 0) == 1'} onChange={change} />)
  fireEvent.change(screen.getAllByLabelText('比较值')[0], { target: { value: '5' } })
  expect(change).toHaveBeenLastCalledWith('(days > 5 and days < 12) or (days + 0) == 1')
})

it('审批人员名单读取失败时说明应先保存，再重新打开这份流程', async () => {
  const record = { id: 4, name: '演示审批', status: 'draft', business_type_label: '请假',
    definition: { config: { routing_version: 2 }, nodes: [] },
    draft_token: 'a'.repeat(64), condition_fields: [], versions: [{ published: false }] }
  const options = vi.fn().mockRejectedValueOnce(new Error('名单读取失败'))
    .mockResolvedValue({ users: [], roles: [], positions: [] })
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/flow/templates') return [record] as never
    if (path === '/v1/flow/templates/4') return record as never
    if (path === '/v1/flow/designer-options') return options()
    return [] as never
  })
  render(<App><FlowConfigPage user={{ user_id: 1, username: '配置', roles: ['custom'], permissions: ['flow:read', 'flow:write'] } as CurrentUser} /></App>)
  fireEvent.click(await screen.findByRole('button', { name: /设\s*计/ }))
  expect(await screen.findByText('审批人员名单未能读取。若已修改，请先保存草稿，再关闭并重新打开这份流程设计。')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /close/i }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: /设\s*计/ }))
  await waitFor(() => expect(options).toHaveBeenCalledTimes(2))
})

it('仅发布已经保存和检查的同一份草稿，旧流程升级须明确选择', async () => {
  const path = '/v1/flow/templates/1'
  let token = 'a'.repeat(64)
  let definition: FlowDefinition = { config: { auto_pass_same_person: true }, nodes: [{ id: 'a', name: '主管审批', type: 'approval' }] }
  let name = '原流程'
  const record = () => ({ id: 1, name, status: 'draft', business_type_label: '请假', definition, draft_token: token, versions: [{ id: 1, version: 1, published: false }] })
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === path) return record() as never
    if (url === '/v1/flow/templates') return [record()] as never
    if (url === '/v1/flow/designer-options') return { users: [], roles: [], positions: [] } as never
    return [] as never
  })
  const put = vi.spyOn(api, 'put').mockImplementation(async (_url, body) => {
    const payload = body as { name: string; definition: FlowDefinition; expected_draft_token: string }
    expect(payload.expected_draft_token).toBe(token)
    name = payload.name; definition = payload.definition; token = (token[0] === 'a' ? 'b' : 'c').repeat(64)
    return {} as never
  })
  const post = vi.spyOn(api, 'post').mockImplementation(async url => (url.endsWith('/validate') ? { ok: true, errors: [], draft_token: token } : { message: '已发布' }) as never)
  const user = { user_id: 1, username: '配置', roles: ['custom'], permissions: ['flow:read', 'flow:write'] } as CurrentUser
  render(<FlowConfigPage user={user} />)
  fireEvent.click(await screen.findByRole('button', { name: /设\s*计/ }))
  const input = await screen.findByLabelText('流程名称')
  const action = (name: RegExp) => screen.getByRole('button', { name })
  const checkDraft = action(/检查流程/)
  const publish = action(/发\s*布/)
  const saveDraft = action(/保存草稿/)
  expect(publish).toBeDisabled()
  fireEvent.click(screen.getByText('自动通过设置'))
  fireEvent.click(screen.getByLabelText('发起人也是审批人时，自动通过该步骤'))
  fireEvent.change(input, { target: { value: '新流程' } })
  expect(checkDraft).toBeDisabled()
  fireEvent.click(saveDraft)
  await waitFor(() => expect(checkDraft).toBeEnabled())
  expect(definition.config).toEqual({ auto_pass_same_person: false })
  fireEvent.click(action(/改用画布路线/)); fireEvent.click(saveDraft)
  await waitFor(() => expect(checkDraft).toBeEnabled())
  expect(definition.config).toEqual({ auto_pass_same_person: false, routing_version: 2 })
  expect(screen.queryByLabelText(/后续审批步骤自动通过/)).not.toBeInTheDocument()
  fireEvent.click(checkDraft)
  await waitFor(() => expect(publish).toBeEnabled())
  fireEvent.click(publish)
  await waitFor(() => expect(post).toHaveBeenCalledWith(path + '/publish', { expected_draft_token: token }))
  expect(put).toHaveBeenCalledTimes(2)
}, 180000)

it('管理员能在条件步骤切换办理方式，保留分支去向，关闭未保存的画布时可返回', async () => {
  const path = '/v1/flow/templates/2'
  const definition = { config: { routing_version: 2 }, nodes: [
    { id: 'c', type: 'condition', name: '按调整后金额判断', branches: {
      cases: [{ expr: 'new_amount > 5000', targets: ['review'], reference: '原审批依据' }], else: [], parallel: true } },
    { id: 'review', type: 'approval', name: '主管审批', approver_rule: { type: 'direct_manager' } },
  ] }
  const record = { id: 2, name: '调薪流程', status: 'draft', business_type_label: '调薪', definition,
    draft_token: 'd'.repeat(64), condition_fields: [{ value: 'new_amount', label: '调整后金额' }], versions: [{ published: false }] }
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === path) return record as never
    if (url === '/v1/flow/templates') return [record] as never
    if (url === '/v1/flow/designer-options') return { users: [], roles: [], positions: [] } as never
    return [] as never
  })
  const save = vi.spyOn(api, 'put').mockResolvedValue({} as never)
  const user = { user_id: 1, username: '配置', roles: ['custom'], permissions: ['flow:read', 'flow:write'] } as CurrentUser
  render(<FlowConfigPage user={user} />)
  fireEvent.click(await screen.findByRole('button', { name: /设\s*计/ }))
  const card = await screen.findByLabelText('按调整后金额判断')
  fireEvent.click(within(card).getByLabelText('编辑按调整后金额判断'))
  const settings = within(await screen.findByLabelText('步骤设置'))
  expect(card).toHaveAttribute('data-selected', 'true')
  const first = settings.getByRole('radio', { name: '只走第一个符合的分支' })
  expect(settings.getByRole('radio', { name: '同时办理所有符合的分支' })).toBeChecked()
  expect(settings.getByLabelText('比较值')).toHaveValue('5000')
  fireEvent.click(first)
  fireEvent.click(settings.getByRole('button', { name: /确\s*定/ }))
  const submit = screen.getByText('保存草稿').closest('button')!
  await waitFor(() => expect(submit).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: /close/i }))
  fireEvent.click(await screen.findByRole('button', { name: '返回继续编辑' }))
  expect(save).not.toHaveBeenCalled()
  fireEvent.click(submit)
  await waitFor(() => expect(save).toHaveBeenCalledWith(path, expect.objectContaining({ definition: {
    ...definition, nodes: [{ ...definition.nodes[0], branches: { ...definition.nodes[0].branches, parallel: false } }, definition.nodes[1]],
  } })))
}, 180000)

it('草稿列表须先打开更多操作，才能选择删除', async () => {
  const draft = {id:8,name:'草稿入口检查',status:'draft',business_type_label:'请假',definition:{nodes:[]},versions:[]}
  vi.spyOn(api,'get').mockResolvedValue([draft] as never)
  const user = {user_id:1,username:'审批设置',roles:['custom'],permissions:['flow:read','flow:write']} as CurrentUser
  render(<FlowConfigPage user={user}/>)
  const more=await screen.findByRole('button',{name:'更多操作：草稿入口检查'})
  expect(screen.queryByText('删除这份草稿')).not.toBeInTheDocument()
  fireEvent.click(more)
  await waitFor(() => expect(screen.getByText('删除这份草稿')).toBeVisible(), {timeout:15000})
})
