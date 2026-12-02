import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { orgApi, type CurrentUser, type Department } from '../api/client'
import DepartmentsPage from '../pages/DepartmentsPage'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
const dept: Department = { id: 17, name: '演示制造部', code: 'DEMO', parent_id: null, level: 1, sort_no: 0, status: 'active' }

function show(whole: boolean, departments: Department[], write = true) {
  vi.spyOn(orgApi, 'listDepartments').mockResolvedValue(departments)
  const save = vi.spyOn(orgApi, 'createDepartment').mockResolvedValue(dept)
  const user: CurrentUser = { user_id: 3, employee_id: 4, username: '部门角色', roles: ['custom'],
    permissions: write ? ['department:read','department:create'] : ['department:read'], data_scope_unrestricted: whole }
  render(<App><DepartmentsPage user={user}/></App>)
  return save
}

it.each([true,false])('按是否管理全公司提供顶层部门和下级部门入口（%s）', async whole => {
  const save = show(whole, [dept])
  fireEvent.click(await screen.findByTestId('add-department'))
  const dialog = screen.getByRole('dialog')
  fireEvent.change(within(dialog).getByTestId('dept-code'), {target:{value:'D101'}})
  fireEvent.change(within(dialog).getByTestId('dept-name'), {target:{value:'演示装配组'}})
  fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
  if (!whole) {
    await within(dialog).findByText('请选择管理范围内的上级部门', {}, {timeout:10000})
    expect(save).not.toHaveBeenCalled()
    fireEvent.mouseDown(within(dialog).getByRole('combobox').closest('.ant-select-selector')!)
    fireEvent.click(await screen.findByText('演示制造部', {selector:'.ant-select-item-option-content'}, {timeout:10000}))
    fireEvent.click(within(dialog).getByRole('button',{name:/创\s*建/}))
  }
  await waitFor(()=>expect(save).toHaveBeenCalledWith({code:'D101', name:'演示装配组', parent_id:whole ? null : dept.id}))
})

it.each([true,false])('人员范围内没有部门时分别提示新增权限和范围（%s）', async write => {
  show(false, [], write)
  await screen.findByText(write ? /当前管理范围内没有可选的上级部门/ : /你的账号没有部门管理权限/)
  expect(screen.queryByRole('button',{name:'新建部门'})).not.toBeInTheDocument()
})
