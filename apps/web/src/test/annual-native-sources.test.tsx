import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import dayjs from 'dayjs'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadNativeSources, type NativeSources } from '../api/annual-opening-sources'
import AnnualNativeSources from '../components/AnnualNativeSources'
import { RoleAccessProvider } from '../components/RoleAccess'
import SalaryProfilesPage from '../pages/SalaryProfilesPage'

configure({ asyncUtilTimeout: 90000 })
const year = dayjs().year()
const who = (visible = true): CurrentUser => ({ user_id: 2, employee_id: 11, username: '只读薪资经办',
  roles: ['configured'], permissions: ['payroll:read'], field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const result = (employee = 11, gross = '9876.5400'): NativeSources => ({ employee_id: employee, year,
  plan_id: 21, plan_version: 1, plan_digest: 'a'.repeat(64), native_read_revision: 'b'.repeat(64),
  opening: { through_period: `${year}-11`, paid_annual: '0.00' }, status: 'REVIEW_REQUIRED',
  months: [{ period: `${year}-11`, wages: [{ detail_id: 77, task_id: 76, period: `${year}-11`, status_label: '已锁定',
    gross_pay: gross, net_pay: gross === '2222.2200' ? '1521.1100' : '9175.4300', original_tax: { income_tax: '101.1100', si_employee: '500.0000', hf_employee: '100.0000' },
    native_snapshot_digest: 'c'.repeat(64), candidate_annual_amount: '0.00', no_annual_income: null,
    items: [{ item_id: 78, name: '原常规工资', amount: gross, item_type_label: '收入', is_annual_candidate: false, needs_original_detail: false, message: '请核对原常规工资' },
      { item_id: 79, name: '原集中发放项目', amount: '0.0000', item_type_label: '收入', is_annual_candidate: true, needs_original_detail: false, message: '本项金额为0，仍需核对是否属于年度款' }],
    adjustments: [{ id: 80, adjust_type_label: '补发', amount: '20.0000', tax_effect: '0.0000', status_label: '待审批' }],
    annual_adoptions: [], issues: [], message: '请逐项核对有没有年度款；没有的也要核对清楚。' }] }],
  excluded_wages: [], wage_count: 1, read_only: true, confirmation_saved: false, message: '请查看原工资和各收入项目，本次未保存确认。' })
const component = (user = who(), employee = 11) => <ConfigProvider locale={zhCN}><App>
  <RoleAccessProvider user={user} read="payroll:read" permission="salary:write" writeField={{ code: 'payroll:view_amount', context: 'payroll' }}>
    <AnnualNativeSources employee={employee} />
  </RoleAccessProvider></App></ConfigProvider>
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/salary-profiles')) return { total: 1, items: [{ id: 11, name: '合成员工', employee_no: 'S11' }] } as never
    if (path.includes('/salary-profiles?')) return { employee_id: 11, total: 1, configuration_token: 'd'.repeat(64), items: [{ id: 31, employee_id: 11,
      effective_from: `${year}-11-01`, monthly_salary: '10000.00', annual_salary: null, monthly_payout_ratio: '1', annual_payout_mode: 'monthly', status: 'active' }] } as never
    if (path.includes('/annual-opening-sources/native?')) return result() as never
    throw new Error('Unexpected path ' + path)
  })
  vi.spyOn(api, 'post').mockResolvedValue({} as never)
  vi.spyOn(api, 'put').mockResolvedValue({} as never)
  vi.spyOn(api, 'patch').mockResolvedValue({} as never)
  vi.spyOn(api, 'delete').mockResolvedValue({} as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
function noWrites() {
  expect(api.post).not.toHaveBeenCalled(); expect(api.put).not.toHaveBeenCalled()
  expect(api.patch).not.toHaveBeenCalled(); expect(api.delete).not.toHaveBeenCalled()
}
async function employeeReady(visible = true) {
  render(<ConfigProvider locale={zhCN}><App><SalaryProfilesPage user={who(visible)} /></App></ConfigProvider>)
  await waitFor(() => expect(screen.getByRole('combobox', { name: '选择员工' })).not.toBeDisabled())
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择员工' }))
  fireEvent.click(await screen.findByText('合成员工（S11）', { selector: '.ant-select-item-option-content' }))
  await screen.findByText(`${year}-11-01`)
}

it('薪资档案只读角色能打开原工资，显示原项目和明确0，不显示确认或内部摘要', async () => {
  await employeeReady()
  fireEvent.click(screen.getByRole('button', { name: '查看原工资' }))
  await screen.findByText(`${year}年11月原工资`)
  expect(api.get).toHaveBeenCalledWith(`/v1/hr/employees/11/annual-opening-sources/native?year=${year}`)
  expect(screen.getByText('9876.54')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '查看工资单77原项目' }))
  await screen.findByText('原集中发放项目'); expect(screen.getByText('本项金额为0，仍需核对是否属于年度款')).toBeInTheDocument()
  expect(screen.getByText('这份工资的调整记录')).toBeInTheDocument(); expect(screen.getByText('20.00')).toBeInTheDocument()
  expect(screen.queryByText('b'.repeat(64))).not.toBeInTheDocument(); expect(screen.queryByText('c'.repeat(64))).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /保存|确认/ })).not.toBeInTheDocument()
  noWrites()
})

it('工资金额隐藏时不显示原工资入口，也不发送原工资读取请求', async () => {
  await employeeReady(false)
  expect(screen.queryByRole('button', { name: '查看原工资' })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('/annual-opening-sources/native'))).toBe(false)
  expect(screen.queryByText('9876.54')).not.toBeInTheDocument(); noWrites()
})

it('显示许可收回后清旧结果，晚到响应不能恢复原工资', async () => {
  const view = render(component()); await screen.findByText('9876.54')
  let finish!: (value: NativeSources) => void
  vi.mocked(api.get).mockImplementation(async () => await new Promise<NativeSources>(resolve => { finish = resolve }) as never)
  fireEvent.click(screen.getByRole('button', { name: '刷新原工资' }))
  await screen.findByText('正在查询原工资，请稍候…')
  view.rerender(component(who(false)))
  await act(async () => finish(result()))
  expect(screen.getByText('当前账号不能查看工资金额。如需核对原工资，请联系管理员开通相应权限。')).toBeInTheDocument()
  expect(screen.queryByText('9876.54')).not.toBeInTheDocument(); noWrites()
})

it('切换员工后不接回上一位员工的晚到金额', async () => {
  let finish!: (value: NativeSources) => void
  vi.mocked(api.get).mockImplementation(async path => path.includes('/employees/11/')
    ? await new Promise<NativeSources>(resolve => { finish = resolve }) as never : result(22, '2222.2200') as never)
  const view = render(component()); await screen.findByText('正在查询原工资，请稍候…')
  view.rerender(component(who(), 22)); await screen.findByText('2222.22')
  await act(async () => finish(result()))
  expect(screen.queryByText('9876.54')).not.toBeInTheDocument(); expect(screen.getByText('2222.22')).toBeInTheDocument(); noWrites()
})

it('缺期初时显示服务器的下一步提示，重试仍只读取', async () => {
  vi.mocked(api.get).mockRejectedValueOnce(new ApiError(409, { code: 'ANNUAL_OPENING_REQUIRED',
    message: '请先在“年度发放计划”中核对并保存所选年份的接续月份和期初金额；如无保存权限，请联系薪资专员。' }))
  render(component()); await screen.findByText('请先在“年度发放计划”中核对并保存所选年份的接续月份和期初金额；如无保存权限，请联系薪资专员。')
  expect(screen.queryByText('9876.54')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^重\s*试$/ })); await screen.findByText('9876.54'); noWrites()
})

it('缺细项和已有采用保持待核对，不把未知金额写成0，也不展示多余原证明', async () => {
  const value = result(); const wage = value.months[0].wages[0]
  value.status = 'NEEDS_REVIEW'; wage.candidate_annual_amount = null
  wage.issues = [{ code: 'ORIGINAL_TAX_BASIS_MISSING', message: '请补齐当时的个税和个人缴费资料' }]
  wage.items[1].needs_original_detail = true; wage.items[1].is_annual_candidate = false
  wage.annual_adoptions = [{ record_id: 81, period: `${year}-11`, concentrated_amount: '0.00', snapshot_matches: false, message: '年度核算记录与这份工资对不上，请核对当时的记录。' }]
  vi.mocked(api.get).mockResolvedValue({ ...value, snapshot: { formula_used: 'base_salary', hire_date: '1990-02-03', secret: 'private-original-proof' } } as never)
  render(component()); await screen.findByText('待逐项核对')
  fireEvent.click(screen.getByRole('button', { name: '查看工资单77原项目' }))
  await screen.findByText('请补齐当时的个税和个人缴费资料')
  expect(screen.getByText('这份工资已有年度核算记录，请先核对，接续时不要重复计算。')).toBeInTheDocument()
  for (const secret of ['base_salary', '1990-02-03', 'private-original-proof', 'ORIGINAL_TAX_BASIS_MISSING']) expect(screen.queryByText(secret)).not.toBeInTheDocument()
  noWrites()
})

it('清单缺行或重复项目时拒绝显示不完整金额，不把缺行当作空清单', async () => {
  const missing = result(); missing.wage_count = 2
  vi.mocked(api.get).mockResolvedValue(missing as never)
  await expect(loadNativeSources(11, year)).rejects.toThrow('原工资清单没有完整显示，请刷新后再核对。')
  const duplicate = result(); duplicate.months[0].wages[0].items.push({ ...duplicate.months[0].wages[0].items[0] })
  vi.mocked(api.get).mockResolvedValue(duplicate as never)
  await expect(loadNativeSources(11, year)).rejects.toThrow('原工资清单没有完整显示，请刷新后再核对。')
  noWrites()
})
