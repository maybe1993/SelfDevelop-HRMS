import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { api, type CurrentUser } from '../api/client'
import { StepFieldSettings } from '../components/StepFieldSettings'
import { RoleAccessProvider } from '../components/RoleAccess'
import FlowConfigPage from '../pages/FlowConfigPage'
import { stepAccessForSave, type StepFieldAccess } from '../utils/approval-step-fields'

const user: CurrentUser = { user_id: 1, username: '审批配置', roles: ['custom'], permissions: ['flow:read','flow:write'], employee_id: 1 }
const catalog = [{ value: 'note', label: '说明', editable: true }, { value: 'start_date', label: '开始日期', editable: false }]
afterEach(() => { cleanup(); vi.restoreAllMocks() })
function Example({ copy = false }: { copy?: boolean }) {
  const [value, setValue] = useState<StepFieldAccess>()
  return <RoleAccessProvider user={user} read="flow:read" permission="flow:write"><StepFieldSettings
    catalog={catalog} copy={copy} leave newStep={false} value={value} onChange={setValue} /></RoleAccessProvider>
}
it('只读项目可以要求已有值；隐藏以后取消必填，计算和请假时段不能选可编辑', () => {
  render(<Example />)
  fireEvent.click(screen.getByText('设置本步骤字段'))
  fireEvent.click(screen.getByText('全部设为只读'))
  const required = screen.getByLabelText('开始日期必填')
  fireEvent.click(required); expect(required).toBeChecked()
  const date = screen.getByLabelText('开始日期的显示方式')
  expect(within(date).queryByText('可补充说明')).not.toBeInTheDocument()
  fireEvent.click(within(date).getByText('隐藏'))
  expect(required).not.toBeChecked(); expect(required).toBeDisabled()
})
it('抄送只有隐藏和只读；转换步骤时删去禁止的设置', () => {
  render(<Example copy />)
  fireEvent.click(screen.getByText('设置本步骤字段'))
  expect(screen.queryByText('可补充说明')).not.toBeInTheDocument()
  expect(screen.queryByText('必填')).not.toBeInTheDocument()
  expect(stepAccessForSave({ note: { mode: 'editable', required: true } }, 'cc_or', false))
    .toEqual({ note: { mode: 'readonly', required: false } })
  expect(stepAccessForSave(undefined, 'approval', false)).toBeUndefined()
  expect(stepAccessForSave(undefined, 'fill', true)).toEqual({})
  expect(stepAccessForSave({ note: { mode: 'readonly', required: false } }, 'notify', true)).toBeUndefined()
})
it('管理员在画布指定字段保存，重新打开仍是所选显示方式和必填值', async () => {
  let definition = { config: { routing_version: 2 }, nodes: [{ id: 'review', type: 'approval', name: '人事核对',
    approver_rule: { type: 'direct_manager' }, field_access: undefined as StepFieldAccess | undefined }] }
  const path = '/v1/flow/templates/1'
  const response = () => ({ id: 1, business_type: 'leave', name: '请假审批', status: 'draft', fields: catalog,
    versions: [{ published: false }], definition, draft_token: 'd'.repeat(64) })
  vi.spyOn(api,'get').mockImplementation(async url => (url === path ? response() : url === '/v1/flow/templates' ? [response()]
    : url === '/v1/flow/designer-options' ? { users: [], roles: [], positions: [] } : []) as never)
  const save = vi.spyOn(api,'put').mockImplementation(async (_path, body) => { definition = (body as {definition:typeof definition}).definition; return {} as never })
  render(<FlowConfigPage user={user}/>)
  fireEvent.click(await screen.findByRole('button',{name:/设\s*计/}))
  fireEvent.click(await screen.findByRole('button',{name:'编辑人事核对'}))
  fireEvent.click(await screen.findByText('设置本步骤字段'))
  const note = screen.getByLabelText('说明的显示方式')
  fireEvent.click(within(note).getByText('可补充说明'))
  fireEvent.click(screen.getByLabelText('说明必填'))
  fireEvent.click(screen.getByRole('button',{name:/确\s*定/}))
  const button = screen.getByRole('button',{name:'保存草稿'})
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(button)
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1))
  expect(definition.nodes[0].field_access).toEqual({ note: { mode:'editable', required:true } })
  fireEvent.click(await screen.findByRole('button',{name:'编辑人事核对'}))
  expect(await screen.findByLabelText('说明必填')).toBeChecked()
}, 180000)
