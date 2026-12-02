import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { hrApi } from '../api/hr'
import ContractManagePage from '../pages/ContractManagePage'

configure({ asyncUtilTimeout: 60000 })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
const user: CurrentUser = { user_id: 8, employee_id: 1, username: '测试人事管理员', roles: ['hr'],
  permissions: ['employee:read', 'employee:write'], field_visibility: {} }
const staff = Array.from({ length: 201 }, (_, i) => ({ id: i + 1, name: '测试员工' + (i + 1), employee_no: 'E' + (i + 1) }))
const start = (who: CurrentUser = user) => {
  vi.spyOn(hrApi, 'listContracts').mockResolvedValue({ total: 0, items: [] })
  render(<ConfigProvider locale={zhCN}><App><ContractManagePage user={who} /></App></ConfigProvider>)
}

it('首轮第二页失败时保留表单，重新加载后可以搜索并选择第201名员工', async () => {
  let fail = true
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/v1/staff-options/contract?page=1&page_size=200') return { total: 201, items: staff.slice(0, 200) }
    if (url === '/v1/staff-options/contract?page=2&page_size=200') {
      if (fail) { fail = false; throw new Error() }
      return { total: 201, items: staff.slice(200) }
    }
    throw new Error('未预期的名单读取')
  })
  start()
  fireEvent.click(await screen.findByRole('button', { name: /新建合同/ }))
  const dialog = await screen.findByRole('dialog')
  await within(dialog).findByText('员工名单未能读全，请重新加载。')
  expect(within(dialog).getByRole('combobox', { name: '员工' })).toBeDisabled()
  expect(within(dialog).getByRole('button', { name: /创\s*建/ })).toBeDisabled()
  fireEvent.change(within(dialog).getByLabelText('合同编号'), { target: { value: 'HT-201' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '重新加载名单' }))
  const picker = within(dialog).getByRole('combobox', { name: '员工' })
  await waitFor(() => expect(picker).toBeEnabled())
  fireEvent.mouseDown(picker.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.change(picker, { target: { value: 'E201' } })
  fireEvent.click(await screen.findByText('测试员工201 (E201)', { selector: '.ant-select-item-option-content' }))
  expect(await within(dialog).findByText('测试员工201 (E201)', { selector: '.ant-select-selection-item' })).toBeInTheDocument()
  expect(within(dialog).getByLabelText('合同编号')).toHaveValue('HT-201')
  expect(within(dialog).getByRole('button', { name: /创\s*建/ })).toBeEnabled()
  expect(get.mock.calls.filter(([path]) => path === '/v1/staff-options/contract?page=2&page_size=200')).toHaveLength(2)
})

it('只读人事账号没有新建合同入口，也不读取员工选择名单', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue([])
  start({ ...user, permissions: ['employee:read'] })
  await screen.findByText('人事合同管理')
  expect(screen.queryByRole('button', { name: /新建合同/ })).not.toBeInTheDocument()
  expect(get.mock.calls.some(([path]) => path.includes('/staff-options/contract'))).toBe(false)
})
