import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, orgApi, type CurrentUser } from '../api/client'
import DepartmentsPage from '../pages/DepartmentsPage'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
const dept = { id: 8, name: '合成部门', parent_id: null, code: 'D', level: 1, status: 'active', sort_no: 0,
  has_leader: true, leader_id: 5, leader_name: '原负责人' }
function show(permissions: string[]) {
  vi.spyOn(orgApi, 'listDepartments').mockResolvedValue([dept])
  const user: CurrentUser = { user_id: 3, username: '部门测试', employee_id: 1, roles: ['custom'], permissions, field_visibility: {} }
  render(<App><DepartmentsPage user={user} /></App>)
}
it('只读角色可看已授权的负责人但不读取选择名单', async () => {
  const get = vi.spyOn(api, 'get')
  show(['department:read'])
  expect(await screen.findByText('原负责人')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /设置.*负责人/ })).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalled()
})
it('HR 能在部门档案改选负责人，保存后重新读取部门', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ total: 2, items: [
    { id: 5, name: '原负责人', employee_no: '一' }, { id: 6, name: '新负责人', employee_no: '二' }] })
  const patch = vi.spyOn(orgApi, 'setDepartmentLeader').mockResolvedValue({ message: '部门负责人已保存。' })
  show(['department:read','department:update'])
  fireEvent.click(await screen.findByRole('button', { name: '设置合成部门负责人' }))
  const list = await screen.findByRole('combobox', { name: '部门负责人' })
  await waitFor(() => expect(list).not.toBeDisabled())
  fireEvent.mouseDown(list)
  fireEvent.click(await screen.findByText('新负责人（二）'))
  fireEvent.click(screen.getByRole('button', { name: '保存负责人' }))
  await waitFor(() => expect(patch).toHaveBeenCalledWith(8,6,5))
  expect(orgApi.listDepartments).toHaveBeenCalledTimes(2)
})
