import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { DocumentReceipt, DocumentRows } from '../api/payroll-source-documents'
import PayrollSourceDocumentsPage from '../pages/PayrollSourceDocumentsPage'
import { AppShell } from '../components/AppShell'

configure({ asyncUtilTimeout: 90000 })
const ID = '10000000-0000-4000-8000-000000000001', OTHER = '10000000-0000-4000-8000-000000000002'
const REGISTER = 'payroll:document_register', READ = 'payroll:document_read'
const who = (permissions = [READ, REGISTER], visible = true): CurrentUser => ({ user_id: 2, employee_id: 11, username: '合成原件经办', roles: ['configured'], permissions,
  field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const receipt = (id = ID, original = false): DocumentReceipt => ({ document_id: id, idempotent: false, status: 'SCOPE_IDENTIFIED', message: '原件已保管，仍需核对原工资，尚未计入工资。',
  rows_available: true, original_available: original, payroll_integration: false })
const partial = (): DocumentRows => ({ document_id: ID, sheet_index: 0, start_row: 1, end_row: 10, partial: true, message: '部分行或内容未提供，请按实际坐标核对。', payroll_integration: false,
  rows: [{ row: 3, complete: false, cells: [{ coordinate: 'A3', kind: 'text', value: 'E001' }, { coordinate: 'D3', kind: 'number', value: '1234.5600' }] }] })
const page = (user: CurrentUser | null = who()) => <ConfigProvider locale={zhCN}><App><PayrollSourceDocumentsPage user={user} /></App></ConfigProvider>
const NativeURL = URL, createUrl = vi.fn(() => 'blob:payroll-original'), revokeUrl = vi.fn()
const downloads: { href: string; filename: string }[] = []
beforeEach(() => {
  createUrl.mockClear(); revokeUrl.mockClear(); downloads.length = 0
  vi.stubGlobal('URL', class extends NativeURL { static createObjectURL = createUrl; static revokeObjectURL = revokeUrl })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { downloads.push({ href: this.href, filename: this.download }) })
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/rows?')) return partial() as never
    if (path.includes('source-documents?')) return { items: [receipt()], page: 1, next_page: null } as never
    return receipt() as never
  })
  vi.spyOn(api, 'upload').mockResolvedValue({ ...receipt(), rows_available: false, status: 'NEEDS_REVIEW', message: '原件已保管，仍待核对。' } as never)
  vi.spyOn(api, 'download').mockResolvedValue({ blob: new Blob(['original-data']), contentType: 'application/octet-stream', disposition: 'attachment; filename="payroll-source.xlsx"' })
  vi.spyOn(api, 'post'); vi.spyOn(api, 'put'); vi.spyOn(api, 'patch'); vi.spyOn(api, 'delete')
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
function pick() { fireEvent.change(screen.getByLabelText('选择工资原件'), { target: { files: [new File(['工号,工资\nE001,1000'], '姓名和账号不得作为页面标题.csv', { type: 'text/csv' })] } }) }
function lookup(id = ID) { fireEvent.change(screen.getByLabelText('原件保管编号'), { target: { value: id } }) }

it.each([null, who([]), who(['payroll:read', 'salary:write'])])('无原件专权时不读取或提供操作：%s', user => {
  render(page(user)); expect(screen.getByTestId('forbidden-state')).toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalled(); expect(api.upload).not.toHaveBeenCalled()
})

it.each([{ permissions: [REGISTER] }, { permissions: [READ] }, { permissions: [REGISTER, READ] }])('金额隐藏时$permissions不登记、不读取内容或目录', ({ permissions }) => {
  render(page(who(permissions, false)))
  expect(screen.getByText('当前账号不能完整查看工资金额，暂不能登记或查阅工资原件。请联系管理员核对显示设置。')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '选择原件' })).not.toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalled(); expect(api.upload).not.toHaveBeenCalled(); expect(api.download).not.toHaveBeenCalled()
})

it('登记角色独立保管文件，只发文件和有效UUID，不显示文件名或读取原文', async () => {
  render(page(who([REGISTER]))); pick()
  expect(screen.queryByText('姓名和账号不得作为页面标题.csv')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '登记并保管' }))
  await screen.findByText('原件已保管，仍待核对。')
  expect(api.get).not.toHaveBeenCalled(); expect(api.download).not.toHaveBeenCalled()
  const [path, form] = vi.mocked(api.upload).mock.calls[0]
  expect(path).toBe('/v1/payroll/source-documents')
  expect(Array.from(form.keys()).sort()).toEqual(['file', 'request_key'])
  expect(form.get('file')).toBeInstanceOf(File)
  expect(form.get('request_key')).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  expect(screen.queryByRole('button', { name: '查阅所选行' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '下载整份原件' })).not.toBeInTheDocument()
})

it('网络中断后沿用同一文件和编号重试登记，回读原凭据', async () => {
  vi.mocked(api.upload).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_UNAVAILABLE', message: '' }))
  render(page(who([REGISTER]))); pick(); fireEvent.click(screen.getByRole('button', { name: '登记并保管' }))
  await screen.findByText('暂时无法确认登记结果')
  expect(screen.getByRole('button', { name: '选择原件' })).toBeDisabled()
  vi.mocked(api.upload).mockResolvedValue({ ...receipt(), idempotent: true, rows_available: false } as never)
  fireEvent.click(screen.getByRole('button', { name: '重试本次登记' }))
  await waitFor(() => expect(api.upload).toHaveBeenCalledTimes(2))
  expect(vi.mocked(api.upload).mock.calls[0][1].get('request_key')).toBe(vi.mocked(api.upload).mock.calls[1][1].get('request_key'))
  expect(vi.mocked(api.upload).mock.calls[0][1].get('file')).toEqual(vi.mocked(api.upload).mock.calls[1][1].get('file'))
  await screen.findByDisplayValue(ID)
  await screen.findByText('已找到上次登记记录，没有重复登记。')
})

it('查看角色只有本人凭据目录，过滤后的空页仍可正常继续翻页', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('page=1&')
    ? { items: [], page: 1, next_page: 2 } as never : { items: [receipt(OTHER)], page: 2, next_page: null } as never)
  render(page(who([READ])))
  await screen.findByText('本页没有可查看的登记记录，可继续翻页或按编号查阅')
  expect(screen.queryByRole('button', { name: '选择原件' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await screen.findByText(OTHER.slice(0, 8))
  expect(api.get).toHaveBeenCalledWith('/v1/payroll/source-documents?page=2&page_size=5')
  expect(api.upload).not.toHaveBeenCalled()
})

it.each(['整件仍待核对', '混合部门凭据范围不足'])('%s也可按明确编号查受控的合法行，不据此开放整件', async mode => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.includes('/rows?')) return partial() as never
    if (path.includes('source-documents?')) return { items: [], page: 1, next_page: null } as never
    if (mode === '混合部门凭据范围不足') throw new ApiError(404, { code: 'NOT_FOUND', message: '原件不存在或无权查看' })
    return { ...receipt(), status: 'NEEDS_REVIEW', rows_available: false } as never
  })
  render(page(who([READ]))); lookup()
  fireEvent.click(screen.getByRole('button', { name: '查看登记记录' }))
  await screen.findByText(mode === '混合部门凭据范围不足' ? '原件不存在或无权查看' : '仍待核对')
  fireEvent.click(screen.getByRole('button', { name: '查阅所选行' }))
  await screen.findByText('1234.5600')
  expect(screen.getByText('A3')).toBeInTheDocument(); expect(screen.getByText('D3')).toBeInTheDocument()
  expect(screen.getByText('本行只显示有权查看的内容')).toBeInTheDocument()
  expect(screen.getByText(/未显示的行或格不能当作空白或0/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '下载整份原件' })).not.toBeInTheDocument()
  expect(api.download).not.toHaveBeenCalled()
})

it('行内容可看但整件未获准时，只显示实际坐标与原值', async () => {
  render(page(who([READ]))); await screen.findByRole('button', { name: '查看这份登记' })
  fireEvent.click(screen.getByRole('button', { name: '查看这份登记' })); await screen.findByLabelText('当前原件保管编号')
  fireEvent.click(screen.getByRole('button', { name: '查阅所选行' })); await screen.findByText('1234.5600')
  expect(screen.getByRole('columnheader', { name: '单元格和原表内容' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '下载整份原件' })).not.toBeInTheDocument()
  expect(screen.queryByText('B3')).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith(`/v1/payroll/source-documents/${ID}/rows?sheet_index=0&start_row=1&end_row=10`)
  expect(api.post).not.toHaveBeenCalled(); expect(api.put).not.toHaveBeenCalled()
})

it('服务器已核对的负数金额和带加号电话保持原文显示', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('/rows?') ? { ...partial(), rows: [{ row: 3, complete: false, cells: [
    { coordinate: 'D3', kind: 'formula_text', value: '-1234.5600' }, { coordinate: 'E3', kind: 'formula_text', value: '+8613800000000' },
  ] }] } as never : { items: [], page: 1, next_page: null } as never)
  render(page(who([READ]))); lookup(); fireEvent.click(screen.getByRole('button', { name: '查阅所选行' }))
  await screen.findByText('-1234.5600'); expect(screen.getByText('+8613800000000')).toBeInTheDocument()
  expect(screen.getByText('D3')).toBeInTheDocument(); expect(screen.getByText('E3')).toBeInTheDocument()
  expect(api.download).not.toHaveBeenCalled()
})

it('整件独立获准时只走受控下载，使用通用文件名且不提供公开原件地址', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('source-documents?') ? { items: [receipt(ID, true)], page: 1, next_page: null } as never : receipt(ID, true) as never)
  render(page(who([READ]))); fireEvent.click(await screen.findByRole('button', { name: '查看这份登记' }))
  fireEvent.click(await screen.findByRole('button', { name: '下载整份原件' }))
  await waitFor(() => expect(api.download).toHaveBeenCalledWith(`/v1/payroll/source-documents/${ID}/download`))
  await waitFor(() => expect(createUrl).toHaveBeenCalledTimes(1))
  expect(downloads).toEqual([{ filename: 'payroll-source.xlsx', href: 'blob:payroll-original' }])
})

it('改查另一原件时不接回上一份迟到的行内容', async () => {
  let finish!: (value: DocumentRows) => void
  vi.mocked(api.get).mockImplementation(async path => path.includes('/rows?')
    ? await new Promise<DocumentRows>(resolve => { finish = resolve }) as never : { items: [], page: 1, next_page: null } as never)
  render(page(who([READ]))); lookup(); fireEvent.click(screen.getByRole('button', { name: '查阅所选行' }))
  await waitFor(() => expect(typeof finish).toBe('function'))
  lookup(OTHER)
  await act(async () => finish(partial()))
  expect(screen.queryByText('1234.5600')).not.toBeInTheDocument()
  expect(screen.getByLabelText('原件保管编号')).toHaveValue(OTHER)
})

it.each([REGISTER, READ])('单独%s的菜单可进入原件页，不连带开放薪资档案或算薪', permission => {
  render(<MemoryRouter initialEntries={['/payroll/source-documents']}><AppShell user={who([permission])} onLogout={() => {}}><span>原件页</span></AppShell></MemoryRouter>)
  expect(screen.getByRole('link', { name: '工资原件' })).toHaveAttribute('href', '/payroll/source-documents')
  expect(screen.queryByRole('link', { name: '薪资档案' })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '算薪与方案' })).not.toBeInTheDocument()
})
