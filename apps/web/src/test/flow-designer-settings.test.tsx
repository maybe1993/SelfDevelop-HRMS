import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
  expect(action(/发\s*布/)).toBeDisabled()
  fireEvent.click(screen.getByLabelText('发起人也是审批人时，自动通过该步骤'))
  fireEvent.change(input, { target: { value: '新流程' } })
  expect(action(/检查流程/)).toBeDisabled()
  fireEvent.click(action(/保存草稿/))
  await waitFor(() => expect(action(/检查流程/)).toBeEnabled())
  expect(definition.config).toEqual({ auto_pass_same_person: false })
  fireEvent.click(action(/改用画布路线/)); fireEvent.click(action(/保存草稿/))
  await waitFor(() => expect(action(/检查流程/)).toBeEnabled())
  expect(definition.config).toEqual({ auto_pass_same_person: false, routing_version: 2 })
  expect(screen.queryByLabelText(/后续审批步骤自动通过/)).not.toBeInTheDocument()
  fireEvent.click(action(/检查流程/))
  await waitFor(() => expect(action(/发\s*布/)).toBeEnabled())
  fireEvent.click(action(/发\s*布/))
  await waitFor(() => expect(post).toHaveBeenCalledWith(path + '/publish', { expected_draft_token: token }))
  expect(put).toHaveBeenCalledTimes(2)
}, 55000)
