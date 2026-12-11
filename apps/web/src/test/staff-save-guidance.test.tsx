import { App, ConfigProvider, Form, type FormInstance } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, orgApi, type CurrentUser } from '../api/client'
import { hrApi } from '../api/hr'
import { insuranceApi } from '../api/insurance'
import ContractManagePage from '../pages/ContractManagePage'
import EmployeesPage from '../pages/EmployeesPage'
import HrRosterPage from '../pages/HrRosterPage'
import InsurancePage from '../pages/InsurancePage'

const uiWait = { timeout: 90000 }
const hr: CurrentUser = { user_id: 1, employee_id: 1, username: '合成人事管理员', roles: ['configured'],
  permissions: ['employee:read', 'employee:write'], field_visibility: { 'employee:view_dates': { personnel: 'visible' } } }
const specialist: CurrentUser = { ...hr, username: '合成社保管理员', permissions: ['insurance:read', 'insurance:write'] }
const renderPage = (page: React.ReactNode) => render(<ConfigProvider locale={zhCN}><App>{page}</App></ConfigProvider>)
const blocked = (reason: string) => new ApiError(409, { code: 'CONFLICT', message: reason })

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async (path) => {
    if (path.startsWith('/v1/staff-options/contract?')) {
      return { total: 1, items: [{ id: 1, name: '合成员工', employee_no: 'A001' }] } as never
    }
    if (path.startsWith('/v1/hr/personnel-effects?')) return { total: 0, items: [], as_of: '2026-12-11' } as never
    return [] as never
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); sessionStorage.clear() })

async function openForm(button: RegExp, title: string) {
  fireEvent.click(await screen.findByRole('button', { name: button }, uiWait))
  return within(await screen.findByRole('dialog', { name: title }, uiWait))
}

async function clickReady(button: () => HTMLElement) {
  await waitFor(() => {
    expect(button()).toBeEnabled()
    expect(button()).not.toHaveClass('ant-btn-loading')
  }, uiWait)
  fireEvent.click(button())
}

it('员工列表读取被拒时指向系统管理员，并保留具体原因', async () => {
  const reason = '当前角色不能查看该部门的员工。'
  vi.spyOn(orgApi, 'listEmployees').mockRejectedValue(new ApiError(403, { code: 'FORBIDDEN', message: reason }))
  renderPage(<EmployeesPage />)
  expect(await screen.findByText('无权查看员工列表。请联系系统管理员核对员工查看权限和人员范围。', {}, uiWait)).toBeInTheDocument()
  const error = within(screen.getByTestId('error-state'))
  expect(error.getByText(reason)).toBeInTheDocument()
  expect(error.getByRole('button', { name: /^重\s*试$/ })).toBeEnabled()
}, 120000)

it('入职结果不明时指向花名册并保留表单，具体原因优先显示', async () => {
  vi.spyOn(hrApi, 'roster').mockResolvedValue({ total: 0, items: [] })
  const reason = '这个工号已存在，请核对员工档案。'
  const save = vi.spyOn(hrApi, 'createEmployee').mockRejectedValueOnce(undefined).mockRejectedValueOnce(blocked(reason))
  renderPage(<HrRosterPage user={hr} />)
  const dialog = await openForm(/办理入职/, '办理入职')
  const name = dialog.getByLabelText('姓名')
  fireEvent.change(name, { target: { value: '合成新员工' } })
  fireEvent.click(dialog.getByRole('button', { name: '确认入职' }))
  expect(await screen.findByText(/请先在花名册核对该员工的档案，确认未保存后再试/, {}, uiWait)).toBeInTheDocument()
  expect(name).toHaveValue('合成新员工')
  await clickReady(() => dialog.getByRole('button', { name: '确认入职' }))
  expect(await screen.findByText(reason, {}, uiWait)).toBeInTheDocument()
  expect(name).toBeInTheDocument()
  expect(name).toHaveValue('合成新员工')
  expect(save).toHaveBeenCalledTimes(2)
  expect(save.mock.calls[1]).toEqual(save.mock.calls[0])
}, 120000)

it('合同新建结果不明时按合同编号指向列表并保留表单，具体原因优先显示', async () => {
  vi.spyOn(hrApi, 'listContracts').mockResolvedValue({ total: 0, items: [] })
  const reason = '合同编号已使用，请填写其他编号。'
  const save = vi.spyOn(hrApi, 'createContract').mockRejectedValueOnce(undefined).mockRejectedValueOnce(blocked(reason))
  const forms = new Set<FormInstance>()
  const useForm = Form.useForm
  vi.spyOn(Form, 'useForm').mockImplementation((form) => {
    const result = useForm(form)
    forms.add(result[0])
    return result
  })
  renderPage(<ContractManagePage user={hr} />)
  const dialog = await openForm(/新建合同/, '新建合同（初签/新签协议）')
  const submit = () => dialog.getByRole('button', { name: /^创\s*建$/ })
  await waitFor(() => expect(submit()).toBeEnabled(), uiWait)
  act(() => {
    forms.forEach((form) => form.setFieldsValue({ employee_id: 1, start_date: dayjs('2026-12-11') }))
  })
  const number = dialog.getByLabelText('合同编号')
  fireEvent.change(number, { target: { value: 'U6-001' } })
  fireEvent.click(submit())
  expect(await screen.findByText(/请先在人事合同管理页按合同编号核对，确认未保存后再试/, {}, uiWait)).toBeInTheDocument()
  expect(number).toHaveValue('U6-001')
  await clickReady(submit)
  expect(await screen.findByText(reason, {}, uiWait)).toBeInTheDocument()
  expect(number).toBeInTheDocument()
  expect(number).toHaveValue('U6-001')
  expect(save).toHaveBeenCalledTimes(2)
  expect(save.mock.calls[1]).toEqual(save.mock.calls[0])
}, 120000)

it.each([
  ['无错误说明', undefined],
  ['未收到完整回执', new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '暂时无法确认操作结果。' })],
])('参保政策保存结果不明时按政策和生效日期指向列表，保留表单 %s', async (_scenario, failure) => {
  vi.spyOn(insuranceApi, 'previewMonth').mockResolvedValue([])
  const reason = '这个参保地编码已存在，请核对生效日期。'
  const save = vi.spyOn(insuranceApi, 'createPolicy').mockRejectedValueOnce(failure).mockRejectedValueOnce(blocked(reason))
  renderPage(<InsurancePage user={specialist} />)
  const dialog = await openForm(/新建政策版本/, '新建参保地政策版本')
  const name = dialog.getByLabelText('政策名称')
  const submit = () => dialog.getByRole('button', { name: /^创\s*建$/ })
  fireEvent.change(dialog.getByLabelText('参保地编码'), { target: { value: 'U6-SI' } })
  fireEvent.change(name, { target: { value: '合成参保政策' } })
  fireEvent.click(submit())
  expect(await screen.findByText(/请先在“参保地政策”列表按政策名称和生效日期核对/, {}, uiWait)).toBeInTheDocument()
  expect(name).toHaveValue('合成参保政策')
  await clickReady(submit)
  expect(await screen.findByText(reason, {}, uiWait)).toBeInTheDocument()
  expect(name).toBeInTheDocument()
  expect(name).toHaveValue('合成参保政策')
  expect(save).toHaveBeenCalledTimes(2)
  expect(save.mock.calls[1]).toEqual(save.mock.calls[0])
}, 120000)
