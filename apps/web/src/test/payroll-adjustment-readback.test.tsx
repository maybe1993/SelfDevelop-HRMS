import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const period = '2026-11'
const taskId = 22
const tasksPath = '/v1/payroll/tasks'
const peoplePath = `${tasksPath}/${taskId}/details?page=1&page_size=50`
const employeeA = { id: 24, employee_no: 'TEST024', employee_name: '调整测试甲', gross_pay: '107.0000',
  tax: '10.0000', final_net_pay: '100.0000', period, status: 'locked', items: [] }
const employeeB = { ...employeeA, id: 25, employee_no: 'TEST025', employee_name: '调整测试乙',
  gross_pay: '215.0000', tax: '20.0000', final_net_pay: '200.0000' }
const detailPath = (id: number) => `/v1/payroll/details/${id}`
const adjustmentPath = `${detailPath(employeeA.id)}/adjustments`
const newAdjustment = { id: 10, amount: '15.0000', reason: '测试原月计件差额' }
const firstRecord = { ...employeeA, adjustments: [{ id: 9, amount: '3.0000', reason: '甲的原调整' }] }
const updatedRecord = { ...firstRecord, status: 'adjusted', final_net_pay: '115.0000',
  adjustments: [...firstRecord.adjustments, newAdjustment] }
const secondRecord = { ...employeeB, adjustments: [{ id: 11, amount: '5.0000', reason: '乙的原调整' }] }
let committed: boolean
let readFirst: () => typeof firstRecord | Promise<typeof firstRecord>

const writer: CurrentUser = { user_id: 7, username: '合成薪资专员', employee_id: 3, roles: ['custom'],
  permissions: ['payroll:read', 'payroll:adjust'], field_visibility: { 'payroll:view_amount': { payroll: 'visible' } } }
const reader = { ...writer, permissions: ['payroll:read'] }
const page = (user = writer) => <ConfigProvider locale={zhCN}><App><PayrollPage user={user} /></App></ConfigProvider>
const reads = (path: string) => vi.mocked(api.get).mock.calls.filter(([url]) => url === path).length

beforeEach(() => {
  committed = false
  readFirst = () => committed ? updatedRecord : firstRecord
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [
      { id: 1, code: 'ADJUST', name: '工资差额回读', version: 'v1', status: 'published', effective_from: '2026-01-01' },
    ] as never
    if (path === tasksPath) return [{ id: taskId, period, status: 'locked', whole_task_visible: true,
      employee_count: 2, total_net: committed ? '315.0000' : '300.0000', total_tax: '30.0000' }] as never
    if (path === peoplePath) {
      const first = committed ? { ...employeeA, status: 'adjusted', final_net_pay: '115.0000' } : employeeA
      return { task_id: taskId, total: 2, read_token: (committed ? 'b' : 'a').repeat(64), items: [first, employeeB] } as never
    }
    if (path === detailPath(employeeA.id)) return await readFirst() as never
    if (path === detailPath(employeeB.id)) return secondRecord as never
    return [] as never
  })
  vi.spyOn(api, 'post').mockImplementation(async path => {
    if (path !== adjustmentPath) throw new Error('出现未声明的测试写入。')
    committed = true
    throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '登记回执不完整。' })
  })
})

afterEach(() => { cleanup(); vi.restoreAllMocks() })

async function openDetails() {
  fireEvent.click(await screen.findByRole('button', { name: '核对工资明细' }))
  const table = within(await screen.findByRole('dialog', { name: `${period}工资明细` }))
  await table.findByText(employeeA.employee_name)
  return table
}

async function openAdjustment(table: ReturnType<typeof within>, employee = employeeA) {
  const row = table.getByRole('row', { name: new RegExp(employee.employee_name) })
  fireEvent.click(within(row).getByRole('button', { name: '办理工资调整' }))
  const title = `${employee.employee_name}（${employee.employee_no}） · ${period} 工资调整`
  const header = await screen.findByText(title, { selector: '.ant-modal-title' })
  const current = header.closest<HTMLElement>('[role="dialog"]')
  if (!current) throw new Error('缺少对应员工的工资调整窗口。')
  await waitFor(() => expect(current).toBeVisible())
  return within(current)
}

async function submitAdjustment(table: ReturnType<typeof within>) {
  const dialog = await openAdjustment(table)
  await dialog.findByText('甲的原调整')
  fireEvent.change(dialog.getByLabelText('调整金额'), { target: { value: '15' } })
  fireEvent.change(dialog.getByLabelText('调整原因和依据'), { target: { value: newAdjustment.reason } })
  fireEvent.click(dialog.getByRole('button', { name: '确认登记' }))
  await dialog.findByText(/暂时无法确认这笔调整是否已登记/)
  expect(dialog.getByRole('button', { name: '确认登记' })).toBeDisabled()
  return dialog
}

function startDelayedRead(dialog: ReturnType<typeof within>) {
  let finish!: (record: typeof firstRecord) => void
  readFirst = () => new Promise(resolve => { finish = resolve })
  fireEvent.click(dialog.getByRole('button', { name: '查看最新调整记录' }))
  return () => act(async () => { finish(updatedRecord) })
}

it('登记回执不明时，核对成功才刷新单人工资、员工明细和批次实发合计', async () => {
  render(page())
  expect(await screen.findByText('¥ 300.0000')).toBeInTheDocument()
  const table = await openDetails()
  const dialog = await submitAdjustment(table)
  const batchReadsBefore = reads(tasksPath)
  const detailReadsBefore = reads(peoplePath)

  readFirst = () => secondRecord
  fireEvent.click(dialog.getByRole('button', { name: '查看最新调整记录' }))
  await dialog.findByText('这份工资的调整记录未读完整，请重新核对。')
  expect(reads(tasksPath)).toBe(batchReadsBefore)
  expect(reads(peoplePath)).toBe(detailReadsBefore)
  expect(dialog.queryByText('乙的原调整')).not.toBeInTheDocument()

  readFirst = () => updatedRecord
  fireEvent.click(dialog.getByRole('button', { name: '查看最新调整记录' }))
  expect(await dialog.findByText(newAdjustment.reason)).toBeInTheDocument()
  expect(dialog.getByText('目前实发合计 115.0000 元')).toBeInTheDocument()
  expect(dialog.getByLabelText('调整金额')).toHaveValue('')
  expect(dialog.getByRole('button', { name: '确认登记' })).toBeDisabled()
  expect(await table.findByText('115.0000')).toBeInTheDocument()
  expect(table.queryByText('100.0000')).not.toBeInTheDocument()
  expect(table.getByText('200.0000')).toBeInTheDocument()
  expect(await screen.findByText('¥ 315.0000')).toBeInTheDocument()
  expect(screen.queryByText('¥ 300.0000')).not.toBeInTheDocument()
  expect(screen.queryByText('工资调整已登记，请核对调整后的实发金额。')).not.toBeInTheDocument()
  expect(reads(tasksPath)).toBe(batchReadsBefore + 1)
  expect(reads(peoplePath)).toBe(detailReadsBefore + 1)
  expect(api.post).toHaveBeenCalledExactlyOnceWith(adjustmentPath, {
    adjust_type: 'supplement', amount: '15', reason: newAdjustment.reason, expected_last_adjustment_id: 9,
  })
})

it('退回只读角色后可重新查看工资，迟到的回读不能恢复原调整表单', async () => {
  const view = render(page())
  const dialog = await submitAdjustment(await openDetails())
  const finish = startDelayedRead(dialog)

  view.rerender(page(reader))
  expect(await screen.findByText('¥ 315.0000')).toBeInTheDocument()
  const readonly = await openDetails()
  const batchReadsBefore = reads(tasksPath)
  const detailReadsBefore = reads(peoplePath)
  await finish()

  expect(readonly.getByText('115.0000')).toBeInTheDocument()
  expect(readonly.queryByRole('button', { name: '办理工资调整' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '确认登记' })).not.toBeInTheDocument()
  expect(screen.queryByText(newAdjustment.reason)).not.toBeInTheDocument()
  expect(reads(tasksPath)).toBe(batchReadsBefore)
  expect(reads(peoplePath)).toBe(detailReadsBefore)
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('换人后只显示新选员工，旧员工的迟到响应不能刷新当前窗口', async () => {
  render(page())
  const table = await openDetails()
  const first = await submitAdjustment(table)
  const finish = startDelayedRead(first)
  const batchReadsBefore = reads(tasksPath)
  const detailReadsBefore = reads(peoplePath)

  const close = first.getByRole('button', { name: /^关\s*闭$/ })
  expect(close).toBeEnabled()
  fireEvent.click(close)
  const second = await openAdjustment(table, employeeB)
  expect(await second.findByText('乙的原调整')).toBeInTheDocument()
  await finish()

  expect(second.getByText('目前实发合计 200.0000 元')).toBeInTheDocument()
  expect(second.queryByText('甲的原调整')).not.toBeInTheDocument()
  expect(screen.queryByText(newAdjustment.reason)).not.toBeInTheDocument()
  expect(second.getByLabelText('调整金额')).toHaveValue('')
  expect(second.getByRole('button', { name: '确认登记' })).toBeDisabled()
  expect(reads(tasksPath)).toBe(batchReadsBefore)
  expect(reads(peoplePath)).toBe(detailReadsBefore)
  expect(api.post).toHaveBeenCalledTimes(1)
})
