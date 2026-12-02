import { App } from 'antd'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { api, type CurrentUser } from '../api/client'
import AttendanceSettingsPage from '../pages/AttendanceSettingsPage'
import { AppShell } from '../components/AppShell'
import { PayrollAttendancePeriods, READ_PAY_PERIOD, WRITE_PAY_PERIOD } from '../components/PayrollAttendancePeriods'

configure({ asyncUtilTimeout: 20000 })
const base = '/v1/payroll/attendance-periods'
const month = '2027-01'
const staff = [{ id: 11, employee_no: 'A011', name: '演示员工甲' }, { id: 19, employee_no: 'A019', name: '演示员工乙' }]
const periods = [{ id: 6, name: '上月二十一日至本月二十日' }]
const row = { id: 12, employee_id: 11, employee_name: staff[0].name, period_name: periods[0].name,
  start_date: '2026-12-21', end_date: '2027-01-20', pay_month: month }
const user = (permissions: string[]): CurrentUser => ({ user_id: 9, username: '专用角色', employee_id: null, roles: [], permissions })
const open = (permissions: string[]) => render(<App><AttendanceSettingsPage user={user(permissions)} /></App>)
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
async function choose(label: string, value: string) {
  fireEvent.mouseDown(await screen.findByLabelText(label))
  fireEvent.click(await screen.findByText(value, { selector: '.ant-select-item-option-content' }))
}
const submit = () => fireEvent.click(screen.getByRole('button', { name: '保存员工的考勤周期' }))
async function fill() {
  change('工资月份', month)
  await choose('适用员工', '演示员工甲（A011）')
  await choose('采用的考勤周期', periods[0].name)
  change('周期开始日期', row.start_date)
  change('周期结束日期', row.end_date)
}
afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('只有查看工资考勤周期权限的角色可从考勤菜单进入，只读当月安排', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(async path => path.endsWith(month) ? [row] : [])
  const person = user([READ_PAY_PERIOD])
  render(<MemoryRouter initialEntries={['/attendance/settings']}><App><AppShell user={person} onLogout={() => {}}>
    <AttendanceSettingsPage user={person} /></AppShell></App></MemoryRouter>)
  expect(screen.getByRole('link', { name: '考勤设置' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '班次设置' })).not.toBeInTheDocument()
  change('工资月份', month)
  await screen.findByText(row.employee_name)
  for (const text of [row.start_date, row.end_date, month, row.period_name]) expect(screen.getByText(text)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存员工的考勤周期' })).not.toBeInTheDocument()
  expect(get.mock.calls.every(([path]) => path.startsWith(base + '?month='))).toBe(true)
})

it('未分配专权的角色没有工资周期面板，也不读取人员和安排', () => {
  const get = vi.spyOn(api, 'get')
  render(<PayrollAttendancePeriods canRead={false} canWrite={false} />)
  expect(screen.queryByText('工资采用的考勤周期')).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalled()
})

it('维护角色仅从专用名单选人，保存工资月份和完整的跨月日期，保存后重新读取', async () => {
  let saved = false
  const get = vi.spyOn(api, 'get').mockImplementation(async path =>
    path === base + '/options' ? { employees: staff, periods } : saved ? [row] : [])
  const post = vi.spyOn(api, 'post').mockImplementation(async () => { saved = true; return { count: 1 } })
  open([READ_PAY_PERIOD, WRITE_PAY_PERIOD])
  await fill()
  submit()
  await screen.findByText('已为 1 名员工保存 2027-01 的考勤周期。')
  await screen.findByText(staff[0].name)
  expect(post).toHaveBeenCalledWith(base, { employee_ids: [11], period_id: 6, pay_month: month,
    start_date: row.start_date, end_date: row.end_date })
  expect(get.mock.calls.every(([path]) => path.startsWith(base))).toBe(true)
})

it('仅有维护权限时可填写；拒绝倒置日期，保留服务器给出的锁定原因供核对', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ employees: staff, periods })
  const post = vi.spyOn(api, 'post').mockRejectedValue(new Error('这名员工的工资已锁定。'))
  open([WRITE_PAY_PERIOD])
  await fill()
  change('周期结束日期', '2026-12-20')
  submit()
  await screen.findByText('结束日期不能早于开始日期。')
  expect(post).not.toHaveBeenCalled()
  change('周期结束日期', row.end_date)
  submit()
  await screen.findByText('这名员工的工资已锁定。')
  expect(get.mock.calls.every(([path]) => path === base + '/options')).toBe(true)
  expect(screen.getByLabelText('周期结束日期')).toHaveValue(row.end_date)
})

it('候选名单加载失败后可以重读，切换工资月份清空上次选择', async () => {
  vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('暂时无法读取员工。')).mockResolvedValue({ employees: staff, periods })
  const post = vi.spyOn(api, 'post')
  open([WRITE_PAY_PERIOD])
  fireEvent.click(await screen.findByRole('button', { name: '重新读取员工和周期' }))
  await choose('适用员工', '演示员工乙（A019）')
  change('工资月份', '2031-03')
  await screen.findByLabelText('适用员工')
  submit()
  await screen.findByText('请至少选择一名员工。')
  await waitFor(() => expect(post).not.toHaveBeenCalled())
})

it('查看和维护人员切换月份后只看到一份表单，并按新月份和新选择保存', async () => {
  let saved = false
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === base + '/options') return { employees: staff, periods }
    return path.endsWith(month) && saved ? [row] : []
  })
  const post = vi.spyOn(api, 'post').mockImplementation(async () => { saved = true; return { count: 1 } })
  render(<App><PayrollAttendancePeriods canRead canWrite /></App>)
  await choose('适用员工', '演示员工乙（A019）')
  change('工资月份', '2031-03')
  await screen.findByLabelText('适用员工')
  await choose('适用员工', '演示员工乙（A019）')
  await fill()
  expect(screen.getAllByRole('button', { name: '保存员工的考勤周期' })).toHaveLength(1)
  expect(screen.getAllByLabelText('适用员工')).toHaveLength(1)
  submit()
  await screen.findByText('已为 1 名员工保存 2027-01 的考勤周期。')
  await screen.findByText(row.employee_name)
  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledWith(base, { employee_ids: [11], period_id: 6, pay_month: month,
    start_date: row.start_date, end_date: row.end_date })
})
