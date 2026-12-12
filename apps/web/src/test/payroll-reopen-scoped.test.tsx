import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { PayrollReopenEmployee, PayrollReopenRevision, PayrollReopenTarget } from '../api/payroll-reopen'
import PayrollPage from '../pages/PayrollPage'

const taskId = 22
const period = '2026-10'
const reopen = `/v1/payroll/tasks/${taskId}/reopen`
const fullDetails = `/v1/payroll/tasks/${taskId}/details?page=1&page_size=50`
const entryName = '按人办理工资重开'
const chooserTitle = `${period} 选择办理员工`
const allowed = { employee_id: 7, detail_id: 41, employee_name: '本部门员工', employee_no: 'A007' }
const outside = { employee_id: 99, detail_id: 120, employee_name: '其他部门员工', employee_no: 'B099' }
const employeeLabel = (row: PayrollReopenEmployee) => `${row.employee_name}（${row.employee_no}）`
const employeePage = (page: number) => `${reopen}/employees?page=${page}&page_size=20`
const user: CurrentUser = {
  user_id: 4, username: '本部门薪资专员', employee_id: 3, roles: ['custom'],
  permissions: ['payroll:read', 'payroll:reopen', 'payroll:issue_payslip', 'payroll:bank_export'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' }, 'employee:view_bank': { payroll: 'visible' } },
}
const original = {
  id: allowed.detail_id, ...allowed, period, status: 'locked', gross_pay: '1000.00',
  tax: '10.00', final_net_pay: '990.00', items: [],
}
const revision: PayrollReopenRevision = {
  id: 6, original_detail_id: allowed.detail_id, reason: '补充病假核对资料', operator: user.username,
  created_at: '2026-12-12T08:04:00Z', status: 'pending_review',
  cancelled_at: null, cancelled_by: null, cancel_reason: null,
}

let employees: PayrollReopenEmployee[]
let taskStatus: string
let wholeVisible: boolean | undefined
let preview: PayrollReopenTarget | null

beforeEach(() => {
  employees = [{ ...allowed, hidden_salary: '合成个人工资额' } as PayrollReopenEmployee]
  taskStatus = 'locked'
  wholeVisible = false
  preview = {
    employee_id: allowed.employee_id, detail_id: allowed.detail_id, status: 'eligible', can_register: true, revisions: [],
  }
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{ id: 1, code: 'SCOPED', name: '部分可见工资核对', version: 'v1',
      status: 'published', effective_from: '2026-01-01' }] as never
    if (path === '/v1/payroll/tasks') return [{ id: taskId, period, status: taskStatus, whole_task_visible: wholeVisible,
      employee_count: 2, total_net: null, total_tax: null }] as never
    if (path === fullDetails) {
      if (!wholeVisible) throw new ApiError(404, { code: 'NOT_FOUND', message: '算薪任务不存在或无权处理' })
      return { task_id: taskId, total: 1, read_token: 'a'.repeat(64), items: [original] } as never
    }
    if (path === employeePage(1) || path === employeePage(2)) {
      const page = path === employeePage(1) ? 1 : 2
      return { items: employees.slice((page - 1) * 20, page * 20), total: employees.length, page, page_size: 20 } as never
    }
    return [] as never
  })
  vi.spyOn(api, 'post').mockImplementation(async (path, payload) => {
    if (path === `${reopen}/preview`) {
      const ids = (payload as { employee_ids: number[] }).employee_ids
      return { items: preview && ids.length === 1 && ids[0] === allowed.employee_id ? [preview] : [] } as never
    }
    if (path === `${reopen}/revisions` && preview?.can_register
      && (payload as { employee_id: number }).employee_id === allowed.employee_id) {
      preview = { ...preview, can_register: false, revisions: [revision] }
      return revision as never
    }
    throw new ApiError(404, { code: 'NOT_FOUND', message: '没有找到可查看的原锁定工资。' })
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function page(access = user) {
  return render(<ConfigProvider locale={zhCN}><PayrollPage user={access} /></ConfigProvider>)
}

async function dialog(title: string) {
  const heading = await screen.findByText(title, { selector: '.ant-modal-title' })
  const modal = heading.closest<HTMLElement>('[role="dialog"]')
  if (!modal) throw new Error('缺少工资重开窗口。')
  return within(modal)
}

async function openChooser() {
  fireEvent.click(await screen.findByRole('button', { name: entryName }))
  return dialog(chooserTitle)
}

it('部分批次按人入口可登记，整批明细即使会拒绝也无需调用', async () => {
  page()
  const picker = await openChooser()
  const employee = await picker.findByRole('button', { name: employeeLabel(allowed) })
  expect(picker.queryByText(outside.employee_name)).not.toBeInTheDocument()
  expect(picker.queryByText('合成个人工资额')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '核对工资明细' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '发放工资条' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '银行代发' })).not.toBeInTheDocument()

  // 修改按钮上的员工编号值不能切换请求目标，选择绑定到已读回的记录。
  employee.setAttribute('value', String(outside.employee_id))
  employee.setAttribute('data-employee-id', String(outside.employee_id))
  fireEvent.click(employee)
  const review = await dialog(`${period} ${employeeLabel(allowed)}工资重开`)
  const save = await review.findByRole('button', { name: '登记重开' })
  fireEvent.change(review.getByLabelText('重开原因'), { target: { value: revision.reason } })
  fireEvent.click(save)
  await review.findByText('已登记，待核对')
  expect(api.get).toHaveBeenCalledWith(employeePage(1))
  expect(api.get).not.toHaveBeenCalledWith(fullDetails)
  expect(api.post).toHaveBeenNthCalledWith(1, `${reopen}/preview`, { employee_ids: [allowed.employee_id] })
  expect(api.post).toHaveBeenNthCalledWith(2, `${reopen}/revisions`, {
    employee_id: allowed.employee_id, reason: revision.reason, request_key: expect.any(String),
  })
  expect(api.post).toHaveBeenNthCalledWith(3, `${reopen}/preview`, { employee_ids: [allowed.employee_id] })
})

it('员工选择后范围变化时服务器拒绝，页面不能登记或切到其他人', async () => {
  page()
  const picker = await openChooser()
  const employee = await picker.findByRole('button', { name: employeeLabel(allowed) })
  preview = null
  fireEvent.click(employee)
  const review = await dialog(`${period} ${employeeLabel(allowed)}工资重开`)
  await review.findByText('没有找到可办理的原锁定工资。请核对工资明细和办理权限。')
  expect(review.queryByRole('button', { name: '登记重开' })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledExactlyOnceWith(`${reopen}/preview`, { employee_ids: [allowed.employee_id] })
})

it('下月已试算的员工仍可选，办理页说明不能登记', async () => {
  preview = { employee_id: allowed.employee_id, detail_id: allowed.detail_id, status: 'next_month_started',
    can_register: false, revisions: [] }
  page()
  const picker = await openChooser()
  fireEvent.click(await picker.findByRole('button', { name: employeeLabel(allowed) }))
  const review = await dialog(`${period} ${employeeLabel(allowed)}工资重开`)
  await review.findByText('该员工下月工资已经试算，本期不能重开。')
  expect(review.queryByRole('button', { name: '登记重开' })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledExactlyOnceWith(`${reopen}/preview`, { employee_ids: [allowed.employee_id] })
})

it('选择员工按服务端分页，上一页重新读取', async () => {
  employees = Array.from({ length: 21 }, (_, index) => {
    if (index === 0) return allowed
    return { employee_id: 100 + index, detail_id: 200 + index,
      employee_name: `范围内员工${index}`, employee_no: `A${100 + index}` }
  })
  page()
  const picker = await openChooser()
  await picker.findByRole('button', { name: employeeLabel(allowed) })
  const last = employeeLabel(employees[20])
  expect(picker.queryByRole('button', { name: last })).not.toBeInTheDocument()
  fireEvent.click(picker.getByRole('button', { name: '下一页' }))
  await picker.findByRole('button', { name: last })
  expect(picker.queryByRole('button', { name: employeeLabel(allowed) })).not.toBeInTheDocument()
  expect(picker.getByRole('button', { name: '下一页' })).toBeDisabled()
  fireEvent.click(picker.getByRole('button', { name: '上一页' }))
  await picker.findByRole('button', { name: employeeLabel(allowed) })
  expect(vi.mocked(api.get).mock.calls.map(([path]) => path).filter(path => path.startsWith(`${reopen}/employees`)))
    .toEqual([employeePage(1), employeePage(2), employeePage(1)])
  expect(api.post).not.toHaveBeenCalled()
})

it.each([
  { label: '只读权限', access: { ...user, permissions: ['payroll:read'] }, status: 'locked', full: false },
  { label: '缺工资读取', access: { ...user, permissions: ['payroll:reopen'] }, status: 'locked', full: false },
  { label: '屏蔽金额', access: { ...user, field_visibility: { 'payroll:view_amount': { payroll: 'masked' as const } } }, status: 'locked', full: false },
  { label: '尚未锁定', access: user, status: 'calculated', full: false },
  { label: '可见范围未确认', access: user, status: 'locked', full: undefined },
])('$label 时不展示按人重开入口', async ({ label, access, status, full }) => {
  taskStatus = status
  wholeVisible = full
  page(access)
  if (label === '缺工资读取') await screen.findByText(/暂无访问权限|无权访问|没有权限/)
  else await screen.findByText(period)
  expect(screen.queryByRole('button', { name: entryName })).not.toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalledWith(employeePage(1))
  expect(api.post).not.toHaveBeenCalled()
})

it('整批可见时沿用原工资明细，发条和银行代发入口照常显示', async () => {
  wholeVisible = true
  page()
  const details = await screen.findByRole('button', { name: '核对工资明细' })
  expect(screen.queryByRole('button', { name: entryName })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '发放工资条' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '银行代发' })).toBeInTheDocument()
  fireEvent.click(details)
  await screen.findByRole('button', { name: '办理工资重开' })
  expect(api.get).toHaveBeenCalledWith(fullDetails)
  expect(api.get).not.toHaveBeenCalledWith(employeePage(1))
})
