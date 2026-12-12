import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const who: CurrentUser = { user_id: 1, username: '合成薪资维护', employee_id: 1, roles: ['custom'], permissions: ['payroll:read', 'payroll:write'], field_visibility: {'payroll:view_amount': {payroll: 'visible'}} }
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{ id: 1, code: 'TAX', name: '计税选项核对', version: 'v1', status: 'draft', effective_from: '2026-01-01' }] as never
    if (path === '/v1/payroll/schemes/1/items') return [{ id: 8, scheme_id: 1, code: 'FREE', name: '已核对免税收入', formula: '20000', item_type: 'income', calc_order: 1, taxable: false, allow_negative: true }] as never
    return [] as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({ message: '合成保存成功' } as never)
  vi.spyOn(api, 'put').mockResolvedValue({ message: '合成保存成功' } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
const page = () => render(<ConfigProvider locale={zhCN}><App><PayrollPage user={who} /></App></ConfigProvider>)
it('新增收入默认计税，明确取消后按不计税提交', async () => {
  page(); fireEvent.click(await screen.findByRole('button', { name: /添加薪资项/ }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByRole('checkbox', { name: '计入工资个税' })).toBeChecked()
  await waitFor(() => expect(within(dialog).getByText(/按 0 元带入公式/)).toBeVisible(), { timeout: 10000 })
  expect(screen.queryByText('请在试算和锁定前核对工资项目')).not.toBeInTheDocument()
  fireEvent.change(within(dialog).getByLabelText('编码'), { target: { value: 'FREE2' } })
  fireEvent.change(within(dialog).getByLabelText('名称'), { target: { value: '合成免税收入' } })
  fireEvent.change(within(dialog).getByLabelText('工资公式'), { target: { value: '20000' } })
  fireEvent.click(within(dialog).getByRole('checkbox', { name: '计入工资个税' }))
  fireEvent.click(within(dialog).getByRole('button', { name: /^添\s*加$/ }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/schemes/1/items', expect.objectContaining({ code: 'FREE2', taxable: false, allow_negative: false })), { timeout: 10000 })
})
it('修改已有不计税收入时保留原选择，不自动改为计税', async () => {
  page(); fireEvent.click(await screen.findByRole('button', { name: 'edit' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByRole('checkbox', { name: '允许金额为负数' })).toBeChecked()
  expect(within(dialog).getByLabelText('编码')).toHaveValue('FREE')
  expect(within(dialog).getByLabelText('编码')).toBeDisabled()
  expect(within(dialog).getByRole('checkbox', { name: '计入工资个税' })).not.toBeChecked()
  fireEvent.change(within(dialog).getByLabelText('名称'), { target: { value: '只改名称' } })
  fireEvent.click(within(dialog).getByRole('button', { name: /^保\s*存$/ }))
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/v1/payroll/schemes/1/items/8', expect.objectContaining({ name: '只改名称', taxable: false, allow_negative: true })), { timeout: 10000 })
})
it('取消新增不保留未保存的免税选择', async () => {
  page(); fireEvent.click(await screen.findByRole('button', { name: /添加薪资项/ }))
  fireEvent.click(await screen.findByRole('checkbox', { name: '计入工资个税' }))
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /取\s*消/ }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: /添加薪资项/ }))
  expect(await screen.findByRole('checkbox', { name: '计入工资个税' })).toBeChecked()
  expect(api.post).not.toHaveBeenCalled(); expect(api.put).not.toHaveBeenCalled()
})

it('变量目录为空仍可填写公式，不反复请求拖住页面', async () => {
  page(); fireEvent.click(await screen.findByRole('button', { name: /添加薪资项/ }))
  const formula = await screen.findByLabelText('工资公式')
  fireEvent.change(formula, { target: { value: '10000' } })
  expect(formula).toHaveValue('10000')
  expect(vi.mocked(api.get).mock.calls.filter(([path]) => path === '/v1/payroll/variable-catalog').length).toBeLessThanOrEqual(4)
  expect(api.post).not.toHaveBeenCalled()
})

it('空白公式先提示补齐，不把空值当作工资项目提交', async () => {
  page()
  fireEvent.click(await screen.findByRole('button', { name: 'edit' }))
  const dialog = within(await screen.findByRole('dialog'))
  const field = dialog.getByLabelText('工资公式')
  fireEvent.change(field, { target: { value: '  ' } })
  expect(field).toHaveValue('  ')
  fireEvent.click(dialog.getByRole('button', { name: /^保\s*存$/ }))
  expect(await dialog.findByText('请填写工资公式或固定金额。', {}, { timeout: 30000 })).toBeVisible()
  expect(field).toHaveAttribute('aria-invalid', 'true')
  expect(api.put).not.toHaveBeenCalled()
})

it('切换到已发布方案时去掉旧草稿的错误和添加入口', async () => {
  const message = '薪资项「基本工资」的公式有误。除数不能为 0，请检查除号后面的数字或算式。'
  vi.mocked(api.get).mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [
      { id: 1, name: '草稿甲', status: 'draft', version: 'v1' },
      { id: 2, name: '方案乙', status: 'published', version: 'v2' },
    ] as never
    return [] as never
  })
  vi.mocked(api.post).mockResolvedValueOnce({ valid: false, message: '请修改后再发布',
    problems: [{ code: '-', name: '工资方案', message }] } as never)
  page()
  fireEvent.click(await screen.findByRole('button', { name: '检查公式' }))
  expect(await screen.findByText(message)).toBeVisible()
  expect(screen.queryByText('工资方案(-)')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /添加薪资项/ })).toBeVisible()
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择薪资方案' }))
  fireEvent.click(await screen.findByText('方案乙（v2）', { selector: '.ant-select-item-option-content' }))
  expect(await screen.findByText('方案：方案乙')).toBeVisible()
  expect(screen.queryByText(message)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /添加薪资项|发布方案/ })).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('新建病假工资差额须主动允许负数，保存时仍为计税收入项', async () => {
  page()
  fireEvent.click(await screen.findByRole('button', { name: /添加薪资项/ }))
  const dialog = within(await screen.findByRole('dialog'))
  const box = dialog.getByRole('checkbox', { name: '允许金额为负数' })
  expect(box).not.toBeChecked()
  fireEvent.change(dialog.getByLabelText('编码'), { target: { value: 'SICK' } })
  fireEvent.change(dialog.getByLabelText('名称'), { target: { value: '病假工资差额' } })
  fireEvent.change(dialog.getByLabelText('工资公式'), { target: { value: 'sick_leave_adjustment' } })
  fireEvent.click(box)
  fireEvent.click(dialog.getByRole('button', { name: /^添\s*加$/ }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/schemes/1/items', expect.objectContaining({
    code: 'SICK', formula: 'sick_leave_adjustment', item_type: 'income', taxable: true, allow_negative: true,
  })), { timeout: 10000 })
})
