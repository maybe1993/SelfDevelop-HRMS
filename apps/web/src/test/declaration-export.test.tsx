import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { DeclarationExportButton } from '../components/DeclarationExport'
import { RoleAccessProvider } from '../components/RoleAccess'
import InsurancePage from '../pages/InsurancePage'
import PayrollPage from '../pages/PayrollPage'

const uiWait = { timeout: 90000 }
const period = '2026-11'
const taxPath = '/v1/payroll/declarations/tax/' + period
const taxLabel = '导出个税申报资料'
const insuranceLabel = '导出社保申报资料'
const user: CurrentUser = {
  user_id: 19, username: '合成经办', employee_id: 102, roles: ['configured'],
  permissions: ['payroll:read', 'payroll:tax_export', 'insurance:read', 'insurance:declaration_export'],
  field_visibility: { 'payroll:view_amount': { payroll: 'visible' }, 'insurance:view_base': { insurance: 'visible' } },
}
const preview = {
  kind: 'tax', period, scope: '负责的部门', employee_count: 2, token: 'review-first', items: [],
}
const excelType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const excel = { blob: new Blob(['excel']), contentType: excelType, disposition: 'attachment; filename="tax-2026-11.xlsx"' }
const nativeUrl = URL
const createUrl = vi.fn(() => 'blob:declaration')
const clickedFiles: string[] = []

function taxButton(who: CurrentUser) {
  return <RoleAccessProvider user={who} read="payroll:read" permission="payroll:write">
    <DeclarationExportButton kind="tax" period={period} />
  </RoleAccessProvider>
}

async function open(button: string, title: string) {
  fireEvent.click(await screen.findByRole('button', { name: button }, uiWait))
  return within(await screen.findByRole('dialog', { name: title }, uiWait))
}

beforeEach(() => {
  clickedFiles.length = 0
  createUrl.mockClear()
  vi.stubGlobal('URL', class extends nativeUrl {
    static createObjectURL = createUrl
    static revokeObjectURL = vi.fn()
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clickedFiles.push(this.download)
  })
  vi.spyOn(api, 'get').mockImplementation(async path => (path === taxPath ? preview : []) as never)
  vi.spyOn(api, 'post').mockResolvedValue([])
  vi.spyOn(api, 'postDownload').mockResolvedValue(excel)
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('按月显示负责范围、人数与记录，凭当次核对编号下载并刷新历史', async () => {
  const record = { id: 12, created_at: '2026-12-12T09:00:00+08:00', operator: '本人操作', scope: '负责的部门', employee_count: 2 }
  vi.mocked(api.get).mockResolvedValueOnce(preview).mockResolvedValueOnce({ ...preview, token: 'review-next', items: [record] })
  render(taxButton(user))
  const dialog = await open(taxLabel, '个税申报资料导出')
  expect(dialog.getByLabelText('申报月份')).toHaveValue(period)
  expect(await dialog.findByText('本次范围：负责的部门', {}, uiWait)).toBeInTheDocument()
  expect(dialog.getByText('可导出人数：2 人')).toBeInTheDocument()
  expect(dialog.getByText(/按权限筛选/)).toHaveTextContent('仅汇总未按借调分段的工资明细')
  expect(dialog.getByText('暂无导出记录')).toBeInTheDocument()
  expect(api.postDownload).not.toHaveBeenCalled()

  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  expect(await dialog.findByText('本人操作', {}, uiWait)).toBeInTheDocument()
  expect(api.postDownload).toHaveBeenCalledExactlyOnceWith(taxPath, { token: 'review-first' })
  expect(vi.mocked(api.get).mock.calls).toEqual([[taxPath], [taxPath]])
  expect(createUrl).toHaveBeenCalledWith(excel.blob)
  expect(clickedFiles).toEqual(['tax-2026-11.xlsx'])
})

it('工资或权限变化后清除旧核对编号，要求重新核对才能下载', async () => {
  vi.mocked(api.postDownload).mockRejectedValueOnce(new ApiError(409, { code: 'DECLARATION_CHANGED', message: '申报资料已经变化。' }))
  vi.mocked(api.get).mockResolvedValueOnce(preview).mockResolvedValueOnce({ ...preview, employee_count: 1, token: 'review-new' })
  render(taxButton(user))
  const dialog = await open(taxLabel, '个税申报资料导出')
  await dialog.findByText('可导出人数：2 人', {}, uiWait)
  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  expect(await dialog.findByText(/请重新核对本月范围和人数后再导出/, {}, uiWait)).toBeInTheDocument()
  expect(dialog.queryByText('可导出人数：2 人')).not.toBeInTheDocument()
  expect(dialog.getByRole('button', { name: '下载 Excel' })).toBeDisabled()
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(createUrl).not.toHaveBeenCalled()

  fireEvent.click(dialog.getByRole('button', { name: '重新核对' }))
  await dialog.findByText('可导出人数：1 人', {}, uiWait)
  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  await dialog.findByText('已开始下载 Excel。', {}, uiWait)
  expect(api.postDownload).toHaveBeenLastCalledWith(taxPath, { token: 'review-new' })
})

it('切换月份后忽略旧月份的读回，零人时仍显示历史并禁止下载', async () => {
  const nextPeriod = '2026-10'
  let resolvePrevious: (value: typeof preview) => void = () => {}
  const previous = new Promise<typeof preview>(resolve => { resolvePrevious = resolve })
  vi.mocked(api.get).mockReturnValueOnce(previous).mockResolvedValueOnce({
    ...preview, period: nextPeriod, scope: '另一个月的负责范围', employee_count: 0, token: '',
    items: [{id: 10, created_at: '2026-11-03T10:20:00+08:00', operator: '先前的本人记录', scope: '负责的部门', employee_count: 1}],
  })
  render(taxButton(user))
  const dialog = await open(taxLabel, '个税申报资料导出')
  fireEvent.change(dialog.getByLabelText('申报月份'), { target: { value: nextPeriod } })
  await dialog.findByText('先前的本人记录', {}, uiWait)
  await act(async () => { resolvePrevious(preview) })
  expect(api.get).toHaveBeenLastCalledWith('/v1/payroll/declarations/tax/' + nextPeriod)
  expect(dialog.queryByText('本次范围：负责的部门')).not.toBeInTheDocument()
  expect(dialog.getByText('可导出人数：0 人')).toBeInTheDocument()
  expect(dialog.getByRole('button', { name: '下载 Excel' })).toBeDisabled()
  expect(api.postDownload).not.toHaveBeenCalled()
})

it('收回可见权限后关闭弹窗，旧下载响应不触发文件或刷新，恢复权限后重新查看', async () => {
  let resolveDownload: (value: typeof excel) => void = () => {}
  vi.mocked(api.postDownload).mockReturnValueOnce(new Promise(resolve => { resolveDownload = resolve }))
  const view = render(taxButton(user))
  const dialog = await open(taxLabel, '个税申报资料导出')
  await dialog.findByText('可导出人数：2 人', {}, uiWait)
  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  view.rerender(taxButton({ ...user, field_visibility: { 'payroll:view_amount': { payroll: 'masked' } } }))
  await act(async () => { resolveDownload(excel) })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: taxLabel })).not.toBeInTheDocument()
  expect(createUrl).not.toHaveBeenCalled()
  expect(api.get).toHaveBeenCalledTimes(1)

  view.rerender(taxButton(user))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  await open(taxLabel, '个税申报资料导出')
  expect(api.get).toHaveBeenCalledTimes(2)
})

it('服务端先收回权限时隐藏已读范围和历史，要求重新核对', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({
    ...preview,
    items: [{ id: 1, created_at: '2026-12-10T00:00:00Z', operator: '旧记录操作人', scope: '旧部门', employee_count: 1 }],
  })
  vi.mocked(api.postDownload).mockRejectedValueOnce(new ApiError(403, { code: 'FORBIDDEN', message: '当前没有申报导出权限。' }))
  render(taxButton(user))
  const dialog = await open(taxLabel, '个税申报资料导出')
  await dialog.findByText('旧记录操作人', {}, uiWait)
  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  expect(await dialog.findByRole('alert', {}, uiWait)).toBeInTheDocument()
  expect(dialog.queryByText('旧记录操作人')).not.toBeInTheDocument()
  expect(dialog.queryByText('可导出人数：2 人')).not.toBeInTheDocument()
  expect(dialog.getByRole('button', { name: '下载 Excel' })).toBeDisabled()
  expect(createUrl).not.toHaveBeenCalled()
})

it('个税和社保页面各自提供入口，两种导出授权不能相互代用', async () => {
  const taxOnly = { ...user, permissions: ['payroll:read', 'payroll:tax_export', 'insurance:read'] }
  const insuranceOnly = { ...user, permissions: ['payroll:read', 'insurance:read', 'insurance:declaration_export'] }
  const pages = (who: CurrentUser) => <><PayrollPage user={who} /><InsurancePage user={who} /></>
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.startsWith('/v1/payroll/declarations/insurance/')) {
      return { ...preview, kind: 'insurance', period: path.split('/').at(-1), token: 'insurance-review' } as never
    }
    return [] as never
  })
  const view = render(pages(taxOnly))
  await screen.findByRole('button', { name: taxLabel }, uiWait)
  await screen.findByText(/社保预览$/, {}, uiWait)
  expect(screen.queryByRole('button', { name: insuranceLabel })).not.toBeInTheDocument()

  view.rerender(pages(insuranceOnly))
  await screen.findByRole('button', { name: '个税资料' }, uiWait)
  expect(screen.queryByRole('button', { name: taxLabel })).not.toBeInTheDocument()
  const dialog = await open(insuranceLabel, '社保申报资料导出')
  await dialog.findByText('可导出人数：2 人', {}, uiWait)
  expect(dialog.getByText(/社保申报金额/)).toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: '下载 Excel' }))
  await dialog.findByText('已开始下载 Excel。', {}, uiWait)
  const month = (dialog.getByLabelText('申报月份') as HTMLInputElement).value
  expect(api.postDownload).toHaveBeenCalledExactlyOnceWith('/v1/payroll/declarations/insurance/' + month, { token: 'insurance-review' })
  expect(clickedFiles).toEqual(['insurance-' + month + '.xlsx'])
})
