import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { App } from 'antd'
import { ApprovalCanvas } from '../components/ApprovalCanvas'
import { RoleAccessProvider } from '../components/RoleAccess'
import type { CurrentUser } from '../api/client'
import { insertStep, lanesOf, mainSteps, moveStep, removeStep, type CanvasStep } from '../utils/flow-canvas'

const step = (id: string): CanvasStep => ({ id, type: 'approval', name: id })
const fork: CanvasStep = { id: '金额判断', name: '金额判断', type: 'condition',
  branches: { cases: [{ expr: 'amount >= 100', targets: ['主管', '财务'] }], else: ['人事'] } }
const source = [fork, step('主管'), step('财务'), step('人事'), step('归档')]
const lane = { owner: fork.id, key: 0 } as const
afterEach(cleanup)

it('在指定分支两个步骤中间插入，同时保留主流程和其他分支', () => {
  const next = insertStep(source, { lane, before: '财务' }, step('复核'))
  expect(lanesOf(next[0]).map(col => col.ids)).toEqual([['主管', '复核', '财务'], ['人事']])
  expect(mainSteps(next)).toEqual(['金额判断', '归档'])
  expect(lanesOf(fork)[0].ids).toEqual(['主管', '财务'])
})
it('移动条件步骤时，分支随之移动；分支内部独立排序', () => {
  const next = moveStep(source, null, '归档', -1)
  expect(mainSteps(next)).toEqual(['归档', '金额判断'])
  const switched = moveStep(next, lane, '财务', -1)
  expect(lanesOf(switched[1]).map(col => col.ids)).toEqual([['财务', '主管'], ['人事']])
  expect(mainSteps(switched)).toEqual(['归档', '金额判断'])
})
it('旧的二选一分支可直接插入，删除步骤会清理引用', () => {
  const old: CanvasStep = { ...fork, condition: { expr: 'days > 3' }, branches: { true: ['主管'], false: [] } }
  const next = insertStep([old, step('主管')], { lane: { owner: old.id, key: 'false' }, before: null }, step('人事'))
  expect(next[0].branches).toEqual({ true: ['主管'], false: ['人事'] })
  expect(removeStep(next, '人事')[0].branches).toEqual({ true: ['主管'], false: [] })
})
function show(write: boolean, nodes: CanvasStep[] = source) {
  const onInsert = vi.fn()
  const user: CurrentUser = { user_id: 12, username: '测试', employee_id: 1, roles: ['custom'],
    permissions: write ? ['flow:read','flow:write'] : ['flow:read'], field_visibility: {} }
  render(<App><RoleAccessProvider user={user} permission="flow:write" read="flow:read">
    <ApprovalCanvas nodes={nodes} typeName={n => n.type === 'condition' ? '条件分支' : '审批'}
      describe={() => []} onEdit={vi.fn()} onDelete={vi.fn()} onMove={vi.fn()} onInsert={onInsert} />
  </RoleAccessProvider></App>)
  return onInsert
}
it('管理员在分支连线上添加步骤时记录所选位置，条件显示中文', () => {
  const insert = show(true)
  const branch = screen.getByRole('region', { name: '金额判断 · 条件 1' })
  expect(within(branch).getByText('金额 不少于 100')).toBeInTheDocument()
  fireEvent.click(within(branch).getByRole('button', { name: '在「财务」前添加步骤' }))
  expect(insert).toHaveBeenCalledWith({ lane, before: '财务' })
})
it('只读角色可以查看分支和调整显示大小，不能编辑', () => {
  show(false)
  expect(screen.getByRole('article', { name: '人事' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /添加步骤|编辑|删除|上移|下移/ })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '缩小画布' }))
  expect(screen.getByRole('button', { name: '75%' })).toBeInTheDocument()
})

it('主流程已有结束步骤时只显示一个终点，仍能在终点前添加步骤', () => {
  const insert = show(true, [step('主管'), {id:'end',type:'end',name:'办理完成'}])
  expect(screen.getByRole('article', {name:'办理完成'})).toBeInTheDocument()
  expect(screen.queryByText('流程结束')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'在主流程末尾添加步骤'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', {name:'在「办理完成」前添加步骤'}))
  expect(insert).toHaveBeenCalledWith({lane:null,before:'end'})
})
