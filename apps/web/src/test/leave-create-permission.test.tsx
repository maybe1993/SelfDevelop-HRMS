import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SchedulePage from '../pages/SchedulePage'
import { scheduleApi } from '../api/schedule'
import { schedulingApi } from '../api/scheduling'
import type { CurrentUser } from '../api/client'
vi.mock('../components/SchedulePeriodWarnings', () => ({ SchedulePeriodWarnings: () => null }))
vi.mock('../components/ScheduleWeeklyWarnings', () => ({ ScheduleWeeklyWarnings: () => null }))
const user = (permissions: string[], roles: string[] = []): CurrentUser => ({is_super: roles.length > 0, user_id: 1, username: 'test', employee_id: 3, roles, permissions})
const leaveWriter = user(['leave:read', 'leave:write'])
beforeEach(() => {
  vi.spyOn(scheduleApi, 'listSchedule').mockResolvedValue({items: []})
  vi.spyOn(scheduleApi, 'employees').mockResolvedValue({total: 0, items: []})
  vi.spyOn(scheduleApi, 'shifts').mockResolvedValue([])
  vi.spyOn(scheduleApi, 'holidays').mockResolvedValue([])
  vi.spyOn(schedulingApi, 'listLeaveTypes').mockResolvedValue([])
  vi.spyOn(scheduleApi, 'leaves').mockResolvedValue({total: 0, items: []})
  vi.spyOn(scheduleApi, 'createLeave').mockResolvedValue({id: 1, message: '已保存'})
})
afterEach(() => {cleanup(); vi.restoreAllMocks()})
async function open(current?: CurrentUser | null) {
  const view = render(<App><SchedulePage user={current}/></App>)
  fireEvent.click(await screen.findByText('请假记录'))
  await screen.findByRole('button', {name: /刷新/})
  return view
}
it.each([
  ['仅请假查看', user(['leave:read'])],
  ['请假查看并有考勤写入', user(['leave:read', 'attendance:write'])],
] as const)('%s直接显示请假记录，刷新后仍无代录入口', async (_, current) => {
  render(<App><SchedulePage user={current}/></App>)
  expect(await screen.findByRole('tab', { name: '请假记录', selected: true })).toBeInTheDocument()
  for (const name of ['排班计划', '节假日调休', '假期类型']) {
    expect(screen.queryByRole('tab', { name })).not.toBeInTheDocument()
  }
  await screen.findByRole('button', {name: /刷新/})
  expect(screen.queryByRole('button', {name: /代录请假/})).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', {name: /刷新/}))
  await waitFor(() => expect(scheduleApi.leaves).toHaveBeenCalledTimes(2))
  expect(screen.queryByRole('button', {name: /代录请假/})).not.toBeInTheDocument()
  expect(scheduleApi.createLeave).not.toHaveBeenCalled()
  expect(scheduleApi.listSchedule).not.toHaveBeenCalled()
  expect(scheduleApi.employees).not.toHaveBeenCalled()
  expect(scheduleApi.shifts).not.toHaveBeenCalled()
  expect(scheduleApi.holidays).not.toHaveBeenCalled()
  expect(schedulingApi.listLeaveTypes).not.toHaveBeenCalled()
})
it.each([
  ['仅考勤写入', user(['attendance:write'])], ['仅请假写入', user(['leave:write'])],
  ['两类写入', user(['attendance:write', 'leave:write'])], ['普通空权限', user([])],
  ['缺少账号', undefined], ['空账号', null],
] as const)('%s不能查看排班或请假，也不发起数据请求', async (_, current) => {
  render(<App><SchedulePage user={current}/></App>)
  expect(await screen.findByText('当前账号没有排班或请假记录的查看权限。')).toBeVisible()
  expect(screen.queryByRole('tab')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name: /批量排班|代录请假|重算当天|导出本月排班/})).not.toBeInTheDocument()
  expect(scheduleApi.leaves).not.toHaveBeenCalled()
  expect(scheduleApi.listSchedule).not.toHaveBeenCalled()
  expect(scheduleApi.employees).not.toHaveBeenCalled()
  expect(scheduleApi.shifts).not.toHaveBeenCalled()
  expect(scheduleApi.holidays).not.toHaveBeenCalled()
  expect(schedulingApi.listLeaveTypes).not.toHaveBeenCalled()
  expect(scheduleApi.createLeave).not.toHaveBeenCalled()
})
it.each([
  ['请假查看和写入', leaveWriter],
  ['超级管理员', user([], ['super_admin'])], ['系统管理员', user([], ['system_admin'])],
] as const)('%s账号保留代录表单和完整名单读取', async (_, current) => {
  await open(current)
  const before = vi.mocked(scheduleApi.employees).mock.calls.length
  fireEvent.click(screen.getByRole('button', {name: /代录请假/}))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByLabelText('员工')).toBeEnabled())
  expect(screen.getByRole('button', {name: /保\s*存/})).toBeDisabled()
  expect(scheduleApi.employees).toHaveBeenCalledTimes(before + 1)
})
it('撤去写权限会关闭表单，旧名单响应不会重新开放；恢复权限需重新打开', async () => {
  const view = await open(leaveWriter)
  let finish!: (v: {total: number; items: []}) => void
  vi.mocked(scheduleApi.employees).mockImplementationOnce(() => new Promise(resolve => {finish = resolve}))
  fireEvent.click(screen.getByRole('button', {name: /代录请假/}))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  view.rerender(<App><SchedulePage user={user(['leave:read'])}/></App>)
  await act(async () => {finish({total: 0, items: []})})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name: /代录请假/})).not.toBeInTheDocument()
  expect(scheduleApi.createLeave).not.toHaveBeenCalled()
  view.rerender(<App><SchedulePage user={leaveWriter}/></App>)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', {name: /代录请假/}))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByLabelText('员工')).toBeEnabled())
  expect(screen.getByRole('button', {name: /保\s*存/})).toBeDisabled()
})

it('只收回请假查看权时，关闭代录并切回仍可查看的排班', async () => {
  const view = await open(leaveWriter)
  fireEvent.click(screen.getByRole('button', { name: /代录请假/ }))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByLabelText('员工')).toBeEnabled())
  expect(scheduleApi.leaves).toHaveBeenCalledTimes(1)
  expect(scheduleApi.listSchedule).not.toHaveBeenCalled()

  view.rerender(<App><SchedulePage user={user(['attendance:read', 'leave:write'])}/></App>)
  expect(await screen.findByRole('tab', { name: '排班计划', selected: true })).toBeInTheDocument()
  await screen.findByRole('button', { name: /刷新/ })
  expect(screen.queryByRole('tab', { name: '请假记录' })).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(scheduleApi.leaves).toHaveBeenCalledTimes(1)
  expect(scheduleApi.createLeave).not.toHaveBeenCalled()
})
