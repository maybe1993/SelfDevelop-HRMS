import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import SalaryProfilesPage from '../pages/SalaryProfilesPage'

const root = '/v1/payroll/sick-leave'
const rulePermission = 'payroll:sick_leave_rule_manage'
const assessPermission = 'payroll:sick_leave_assess'
const current: CurrentUser = {
  user_id: 2, username: '合成薪资专员', employee_id: 11, roles: ['configured'],
  permissions: ['payroll:read', rulePermission, assessPermission], data_scope_unrestricted: true,
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' } },
}
const date = '2026-12-01'
const rule = { id: 24, version: 2, effective_from: date, policy_code: 'SH', duration_mode: 'calendar_year',
  reason: '地区现行规则', bands: [{ service_from_months: 0, service_to_months: null,
    duration_from_days: '0', duration_to_days: null, pay_percent: '80' }] }
const assessment = { id: 33, version: 2, effective_from: date, employee_id: 11, service_months: 24,
  monthly_base: '3500.00', source: '合成工龄证明', reason: '本日最近一次核定' }
const view = (user = current) => <ConfigProvider locale={zhCN}><App><SalaryProfilesPage user={user} /></App></ConfigProvider>

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/')) return { total: 1, items: [{ id: 11, employee_no: 'T11', name: '合成员工' }] } as never
    if (path.includes('/salary-profiles?')) return { items: [], total: 0 } as never
    if (path === `${root}/regions?offset=0&limit=100`) return { items: [{ code: 'SH', name: '上海' }], has_more: true } as never
    if (path === `${root}/regions?offset=1&limit=100`) return { items: [{ code: 'HZ', name: '杭州' }], has_more: false } as never
    if (path.startsWith(`${root}/rules?`)) return { items: [rule, { ...rule, id: 23, version: 1, reason: '地区原规则' }], has_more: false } as never
    if (path === `${root}/employees/11/assessments?offset=0&limit=25`) {
      return { items: [assessment, { ...assessment, id: 32, version: 1, monthly_base: '3000.00' }], has_more: false } as never
    }
    throw new Error('Unexpected path ' + path)
  })
  vi.spyOn(api, 'post').mockResolvedValue({ ...rule, id: 100, version: 3 } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

async function pick(label: string, option: string) {
  const select = screen.getByRole('combobox', { name: label })
  await waitFor(() => expect(select).not.toBeDisabled())
  fireEvent.mouseDown(select)
  fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
}

it('按参保地分页读取，核对分档百分数，同日另存时只采用当天最新版', async () => {
  render(view())
  expect(screen.getByText('算薪时使用病假当天生效的参保地规则。')).toBeVisible()
  expect(screen.getByText('规则保留历史版本。工资方案须单列允许负数的病假工资差额收入项，公式直接使用“病假工资差额”。')).toBeVisible()
  expect(screen.queryByText(/暂未接入.*算薪/)).not.toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('button', { name: '加载更多参保地' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: '加载更多参保地' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(`${root}/regions?offset=1&limit=100`))
  await pick('社保参保地', '上海（SH）')
  await screen.findByText('地区原规则')
  expect(screen.getByText('第 1 版 · 旧版')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '同日更正规则' }))
  const dialog = within(await screen.findByRole('dialog', { name: '同日更正病假工资规则' }))
  expect(dialog.getByLabelText('生效日期')).toBeDisabled()
  expect(dialog.getByLabelText('支付比例（%）')).toHaveValue('80')
  fireEvent.click(dialog.getByRole('button', { name: '添加分档' }))
  expect(dialog.getAllByLabelText('支付比例（%）')).toHaveLength(2)
  fireEvent.click(dialog.getByRole('button', { name: '删除第 2 档' }))
  expect(dialog.getAllByLabelText('支付比例（%）')).toHaveLength(1)
  fireEvent.change(dialog.getByLabelText('支付比例（%）'), { target: { value: '85.25' } })
  fireEvent.change(dialog.getByLabelText('维护原因'), { target: { value: '合成规则更正' } })
  fireEvent.click(dialog.getByRole('button', { name: '保存规则' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(`${root}/rules`, {
    policy_code: 'SH', effective_from: date, duration_mode: 'calendar_year',
    bands: [{ service_from_months: 0, service_to_months: null, duration_from_days: '0',
      duration_to_days: null, pay_percent: '85.25' }],
    reason: '合成规则更正', expected_version_id: 24,
  }))
})

it('同日核定提交原版本编号，后台发现已有更新版本时保留输入并阻止旧表单重试', async () => {
  vi.mocked(api.post).mockRejectedValue(new ApiError(409, {
    code: 'SICK_LEAVE_ASSESSMENT_NEEDS_REVIEW', message: '同一生效日已有新的病假工资资料，请重新读取后再保存。',
  }))
  render(view({ ...current, data_scope_unrestricted: false }))
  await pick('选择员工', '合成员工（T11）')
  await screen.findByText('3000.00')
  expect(screen.getByText('病假当天缺少适用的工龄或病假月工资基数时，请先由薪资专员核定。')).toBeVisible()
  expect(screen.getByText('试算发现有待核对的病假时，请在工资明细逐日确认原方案已计入的金额。')).toBeVisible()
  expect(screen.getByText('保存后用原方案、月份和人员重新试算。系统只计病假应付与原方案已计入金额的差额，核对后再锁定。')).toBeVisible()
  expect(screen.getByText('已锁定工资保留原金额和当时的病假依据。确需重算时，请在工资明细核对能否按人重开。')).toBeVisible()
  expect(screen.queryByText(/暂未接入.*算薪/)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '同日更正核定' }))
  const dialog = within(await screen.findByRole('dialog', { name: '同日更正员工病假工资核定' }))
  expect(dialog.getByLabelText('生效日期')).toBeDisabled()
  fireEvent.change(dialog.getByLabelText('核定工龄（整月）'), { target: { value: '25' } })
  fireEvent.change(dialog.getByLabelText('病假月工资基数（元）'), { target: { value: '3666.25' } })
  fireEvent.change(dialog.getByLabelText('核定原因'), { target: { value: '合成工龄更正' } })
  fireEvent.click(dialog.getByRole('button', { name: '保存核定' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(`${root}/employees/11/assessments`, {
    effective_from: date, service_months: 25, monthly_base: '3666.25', source: '合成工龄证明',
    reason: '合成工龄更正', expected_version_id: 33,
  }))
  await dialog.findByText(/同一生效日已有新的病假工资资料/)
  expect(dialog.getByRole('button', { name: '保存核定' })).toBeDisabled()
  expect(dialog.getByLabelText('病假月工资基数（元）')).toHaveValue('3666.25')
})

it('收到不完整的保存回执时重新读取记录，不报保存成功或再次提交', async () => {
  vi.mocked(api.post).mockResolvedValueOnce({ id: 100 } as never)
  render(view({ ...current, data_scope_unrestricted: false }))
  await pick('选择员工', '合成员工（T11）')
  await screen.findByText('3000.00')
  fireEvent.click(screen.getByRole('button', { name: '同日更正核定' }))
  const dialog = within(await screen.findByRole('dialog', { name: '同日更正员工病假工资核定' }))
  fireEvent.change(dialog.getByLabelText('核定原因'), { target: { value: '保存后核对回执' } })
  fireEvent.click(dialog.getByRole('button', { name: '保存核定' }))
  await dialog.findByText(/暂时无法确认是否保存/)
  const save = dialog.getByRole('button', { name: '保存核定' })
  expect(save).toBeDisabled()
  expect(dialog.getByLabelText('核定原因')).toHaveValue('保存后核对回执')
  expect(screen.queryByText('已保存病假工资资料，过去的版本仍可查看。')).not.toBeInTheDocument()
  fireEvent.click(save)
  expect(api.post).toHaveBeenCalledTimes(1)
  await waitFor(() => expect(vi.mocked(api.get).mock.calls.filter(([path]) => path.includes('/assessments')).length).toBe(2))
})

it.each([
  { ...current, permissions: ['payroll:read'] },
  { ...current, data_scope_unrestricted: false, field_visibility: { 'payroll:view_amount': { payroll: 'masked' as const } } },
])('缺地区管理范围或完整金额许可时不显示对应面板，也不发病假工资请求', async user => {
  render(view(user))
  await pick('选择员工', '合成员工（T11）')
  expect(screen.queryByText('按参保地设置病假工资')).not.toBeInTheDocument()
  expect(screen.queryByText('员工病假工资核定')).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.startsWith(root))).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})
