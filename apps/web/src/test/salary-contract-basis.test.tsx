import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import SalaryProfilesPage from '../pages/SalaryProfilesPage'

configure({ asyncUtilTimeout: 90000 })
const v = 'a'.repeat(64)
const current = { id: 4, employee_id: 3, effective_from: '2026-01-01', monthly_salary: '5000.00', annual_salary: null,
  annual_payout_mode: 'monthly', monthly_payout_ratio: '1.0000', currency: 'CNY', status: 'active' }
const adjusted = { ...current, id: 9, effective_from: '2026-03-16', monthly_salary: '6200.00' }
const who = (write: boolean, money: boolean): CurrentUser => ({ user_id: 4, employee_id: 3, username: '合成薪资经办', roles: ['configured'],
  permissions: write ? ['payroll:read','salary:write'] : ['payroll:read'], field_visibility: money ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
async function select(label: string, text: string) {
  const combo = await screen.findByRole('combobox', { name: label })
  fireEvent.mouseDown(combo.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' }))
}
let prior: object[]
beforeEach(() => {
  prior = []
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/salary-profiles')) return { total: 1, items: [{ id: 3, employee_no: 'SYN3', name: '合成人员' }] } as never
    if (path.includes('/salary-profiles?')) return { employee_id: 3, total: 2, configuration_token: v, items: [adjusted, current] } as never
    if (path.endsWith('/contract-basis/contracts')) return { items: [{ id: 77, contract_no: '合成劳动合同', contract_version: v, start_date: '2025-01-01', end_date: null }] } as never
    const root = path.includes('/4/contract-basis')
    return { profile_id: root ? 4 : 9, root_profile_id: 4, root_monthly_salary: '5000.00', root_effective_from: '2026-01-01',
      can_register: root, version: prior.length, status: prior.length ? 'mismatch' : 'unrecorded', items: prior } as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({} as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function open(write = true, money = true) {
  render(<ConfigProvider locale={zhCN}><App><SalaryProfilesPage user={who(write, money)} /></App></ConfigProvider>)
  await waitFor(() => expect(screen.getByRole('combobox', { name: '选择员工' })).not.toBeDisabled())
  await select('选择员工', '合成人员（SYN3）'); await screen.findByText('2026-03-16')
}
it('后续档案回看首份月薪，纸本金额不一致只能登记差异', async () => {
  await open()
  fireEvent.click(screen.getAllByRole('button', { name: '月薪合同依据' })[0])
  await screen.findByText('未登记合同依据'); expect(screen.queryByRole('button', { name: '登记合同依据' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '查看首份月薪档案' }))
  fireEvent.click(await screen.findByRole('button', { name: '登记合同依据' }))
  await select('依据来源', '纸本劳动合同')
  fireEvent.change(screen.getByLabelText('纸本归档编号'), { target: { value: '纸本-SYN1' } })
  fireEvent.change(screen.getByLabelText('工资条款位置（选填）'), { target: { value: '第3页' } })
  fireEvent.change(screen.getByLabelText('合同约定月薪（元）'), { target: { value: '4900.00' } })
  expect(screen.queryByRole('button', { name: '登记核对结果' })).not.toBeInTheDocument()
  prior = [{ version: 1, source_kind: 'paper', archive_no: '纸本-SYN1', clause_location: '第3页', agreed_monthly_salary: '4900.00',
    profile_monthly_salary: '5000.00', amount_matches: false, verified_by_name: '薪资经办' }]
  fireEvent.click(screen.getByRole('button', { name: '登记差异' }))
  await screen.findByText('合同约定与原档案金额不一致，待核对。')
  expect(api.post).toHaveBeenCalledWith('/v1/hr/employees/3/salary-profiles/4/contract-basis', {
    expected_version: 0, source_kind: 'paper', agreed_monthly_salary: '4900.00', archive_no: '纸本-SYN1', clause_location: '第3页',
  })
  expect(screen.queryByText(/已核对，合同约定月薪与原档案一致/)).not.toBeInTheDocument()
})
it('按服务器返回的本人系统合同和当前版本核对首份月薪', async () => {
  await open(); fireEvent.click(screen.getAllByRole('button', { name: '月薪合同依据' })[1])
  fireEvent.click(await screen.findByRole('button', { name: '登记合同依据' }))
  await select('依据来源', '系统内的劳动合同')
  await waitFor(() => expect(screen.getByRole('combobox', { name: '劳动合同' })).not.toBeDisabled())
  await select('劳动合同', '合成劳动合同（2025-01-01 起）')
  fireEvent.change(screen.getByLabelText('合同约定月薪（元）'), { target: { value: '5000' } })
  fireEvent.click(screen.getByRole('button', { name: '登记核对结果' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/hr/employees/3/salary-profiles/4/contract-basis',
    { expected_version: 0, source_kind: 'system', agreed_monthly_salary: '5000', contract_id: 77, expected_contract_version: v }))
})
it('只读薪资经办能查依据，不能登记', async () => {
  await open(false); fireEvent.click(screen.getAllByRole('button', { name: '月薪合同依据' })[1]); await screen.findByText('未登记合同依据')
  expect(screen.queryByRole('button', { name: '登记合同依据' })).not.toBeInTheDocument()
})
it('工资金额隐藏时页面不开放合同金额依据，也不读取依据', async () => {
  await open(true, false)
  expect(screen.queryByRole('button', { name: '月薪合同依据' })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('/contract-basis'))).toBe(false)
})
