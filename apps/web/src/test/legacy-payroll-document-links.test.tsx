import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { DocumentPositions, LegacyDocumentLinks, LegacyDocumentWage, WageDocumentLink } from '../api/legacy-payroll-document-links'
import LegacyPayrollDocumentLinks from '../components/LegacyPayrollDocumentLinks'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const YEAR = dayjs().year(), DOC = '10000000-0000-4000-8000-000000000001', DIGEST = 'a'.repeat(64), PREVIOUS = 'b'.repeat(64)
const permissions = ['payroll:read', 'payroll:document_read', 'salary:write', 'payroll:document_register']
const who = (rights = permissions, visible = true): CurrentUser => ({ user_id: 3, employee_id: 3, username: '合成核对经办', roles: ['configured'], permissions: rights,
  field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
const positions = (): DocumentPositions => ({ wage: { sheet_index: 0, row: 2, employee_number_kind: 'original', employee_number_coordinate: 'A2', period_coordinate: 'B2', amounts: {
  gross_income: { coordinate: 'C2', label_coordinate: 'C1' }, net_paid: { coordinate: 'D2', label_coordinate: 'D1' }, income_tax: { coordinate: 'E2', label_coordinate: 'E1' },
  si_employee: { coordinate: 'F2', label_coordinate: 'F1' }, hf_employee: { coordinate: 'G2', label_coordinate: 'G1' },
} }, items: [{ sheet_index: 0, row: 2, employee_number_kind: 'original', employee_number_coordinate: 'A2', period_coordinate: 'B2',
  item_key: 'BASE', original_item_id: 'OLD-BASE', identity_kind: 'label', identity_coordinate: 'H1', amount_coordinate: 'H2' }] })
const link = (changes: Partial<WageDocumentLink> = {}): WageDocumentLink => ({ id: 61, version: 1, digest: PREVIOUS, previous_digest: null, document_id: DOC,
  positions: positions(), created_by: 3, created_at: `${YEAR}-12-01T09:00:00+08:00`, reason: '首次逐项核对', integrity_verified: true, current_for_review: true,
  status: 'LINKED', message: '原件和原工资位置已核对。', ...changes })
const wage = (changes: Partial<LegacyDocumentWage> = {}): LegacyDocumentWage => ({ wage_id: 40, wage_version_id: 41, source_version: 1, source_digest: DIGEST,
  period: `${YEAR}-09`, source_system: '原薪资系统', original_wage_key: 'OLD-WAGE-09', source_current: true, source_complete: true,
  amounts: { gross_income: '1000.00', net_paid: '900.00', income_tax: '10.00', si_employee: '60.00', hf_employee: '30.00' },
  income_items: [{ item_key: 'BASE', original_item_id: 'OLD-BASE', label: '基本工资', purpose: 'regular', amount: '1000.00' }], no_annual_income: true,
  expected_previous_digest: null, can_link: true, status: 'UNLINKED', message: '请登记原件中的实际位置。', links: [], ...changes })
const state = (rows = [wage()], changes: Partial<LegacyDocumentLinks> = {}): LegacyDocumentLinks => ({ employee_id: 3, year: YEAR, month: null,
  can_link: true, can_register_originals: true, page: 1, page_size: 20, total: rows.length, items: rows, payroll_integration: false, message: '原件位置只供核对，不改变工资。', ...changes })
const panel = (user = who(), employee = 3) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write">
  <LegacyPayrollDocumentLinks employee={employee} /></RoleAccessProvider></App></ConfigProvider>
beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue(state() as never)
  vi.spyOn(api, 'post').mockResolvedValue({ id: 61, idempotent: false, link: link(), payroll_integration: false, message: '原件位置已保存。' } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
const fill = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
async function openNew() {
  render(panel()); fireEvent.click(await screen.findByRole('button', { name: '登记原件位置' }))
  await screen.findByLabelText('关联原件保管编号')
  fill('关联原件保管编号', DOC); fill('工资合计员工所在行', '2'); fill('工资合计工号格', 'A2'); fill('工资合计月份格', 'B2')
  for (const [label, col] of [['应发工资', 'C'], ['实发工资', 'D'], ['个人所得税', 'E'], ['个人社保', 'F'], ['个人公积金', 'G']]) {
    fill(`${label}金额格`, `${col}2`); fill(`${label}栏目标题格`, `${col}1`)
  }
  fireEvent.click(screen.getByRole('button', { name: '沿用上方工作表、行号、工号和月份位置' }))
  fill('项目1名称或编号格', 'H1'); fill('项目1金额格', 'H2'); fill('原件位置登记说明', '核对九月原工资各项位置')
}

it.each([{ name: '缺少原件查看', rights: ['payroll:read'], visible: true }, { name: '金额隐藏', rights: permissions, visible: false }])('$name时不请求或显示原件位置', ({ rights, visible }) => {
  render(panel(who(rights, visible)))
  expect(screen.getByText(/查看逐月原件位置需要/)).toBeInTheDocument(); expect(api.get).not.toHaveBeenCalled(); expect(api.post).not.toHaveBeenCalled()
})

it('只读经办和按本人范围授权的员工只看服务端已核对的位置及历史，不显示修改入口', async () => {
  vi.mocked(api.get).mockResolvedValue(state([wage({ status: 'LINKED', expected_previous_digest: PREVIOUS, links: [link()] })], { can_link: false, can_register_originals: false }) as never)
  render(panel(who(['payroll:read', 'payroll:document_read'])))
  fireEvent.click(await screen.findByRole('button', { name: '查看原工资版本41的位置历史' }))
  await screen.findByText(`原件保管编号：${DOC}`)
  expect(screen.getByText(/应发工资：金额在C2/)).toBeInTheDocument()
  expect(screen.getByText('当前只能查看，不能登记或更正原件位置。')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '更正原件位置' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})

it('资料不齐不当作零工资或没有年度款，不显示未核对位置', async () => {
  vi.mocked(api.get).mockResolvedValue(state([
    wage({ source_current: false, source_complete: false, amounts: null, income_items: [], no_annual_income: null, can_link: false, status: 'NEEDS_REVIEW', links: [] }),
    wage({ wage_version_id: 42, source_version: 2, can_link: false, status: 'NEEDS_REVIEW', expected_previous_digest: PREVIOUS,
      links: [link({ positions: null, integrity_verified: false, current_for_review: false, status: 'NEEDS_REVIEW' })] }),
  ], { can_link: false, can_register_originals: false }) as never)
  render(panel(who(['payroll:read', 'payroll:document_read']))); await screen.findByText('待补原资料')
  fireEvent.click(screen.getByRole('button', { name: '查看原工资版本42的位置历史' }))
  await screen.findByText('这份记录的原件位置暂未核对完整，旧记录仍保留。')
  expect(screen.queryByText(/应发工资：金额在C2/)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '登记原件位置' })).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})

it('正常登记只提交原工资身份、原件编号、完整位置和说明，不自报工资金额', async () => {
  await openNew(); fireEvent.click(screen.getByRole('button', { name: '核对后另存' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  const [path, body] = vi.mocked(api.post).mock.calls[0]
  expect(path).toBe(`/v1/hr/employees/3/legacy-payroll-document-links?year=${YEAR}`)
  expect(body).toEqual({ wage_version_id: 41, expected_wage_digest: DIGEST, document_id: DOC, positions: positions(), request_key: expect.any(String),
    reason: '核对九月原工资各项位置', expected_previous_digest: null })
  expect((body as { request_key: string }).request_key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
})

it('历史来源仍按每项许可补档，更正另存时带上原前版并保留旧历史', async () => {
  vi.mocked(api.get).mockResolvedValue(state([wage({ source_current: false, status: 'HISTORY', expected_previous_digest: PREVIOUS,
    links: [link({ current_for_review: false, status: 'HISTORY' })] })]) as never)
  render(panel()); fireEvent.click(await screen.findByRole('button', { name: '更正原件位置' }))
  await screen.findByLabelText('关联原件保管编号'); expect(screen.getByLabelText('应发工资金额格')).toHaveValue('C2')
  fill('原件位置登记说明', '补齐旧版原工资对应的原件')
  fireEvent.click(screen.getByRole('button', { name: '核对后另存' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ expected_previous_digest: PREVIOUS, wage_version_id: 41 })))
  await screen.findByRole('button', { name: '查看原工资版本41的位置历史' }); fireEvent.click(screen.getByRole('button', { name: '查看原工资版本41的位置历史' }))
  await screen.findByText('登记说明：首次逐项核对')
})

it('登记结果不明确时保留同一编号和位置重试，不重复新建', async () => {
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_UNAVAILABLE', message: '' }))
  await openNew(); fireEvent.click(screen.getByRole('button', { name: '核对后另存' }))
  await screen.findByText('暂时无法确认登记结果')
  expect(screen.getByLabelText('关联原件保管编号')).toBeDisabled()
  vi.mocked(api.post).mockResolvedValue({ id: 61, idempotent: true, link: link(), payroll_integration: false, message: '已找到记录' } as never)
  fireEvent.click(screen.getByRole('button', { name: '重试本次登记' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(vi.mocked(api.post).mock.calls[1][1]).toEqual(vi.mocked(api.post).mock.calls[0][1])
  await screen.findByText('已找到上次登记记录，没有重复保存。')
})

it('更换所选员工后只显示新员工资料，旧响应不恢复到页面', async () => {
  let finish!: (value: LegacyDocumentLinks) => void
  vi.mocked(api.get).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const view = render(panel())
  await waitFor(() => expect(typeof finish).toBe('function'))
  vi.mocked(api.get).mockResolvedValue(state([wage({ original_wage_key: 'NEW-EMPLOYEE-WAGE' })], { employee_id: 4 }) as never)
  view.rerender(panel(who(), 4)); await screen.findByText('NEW-EMPLOYEE-WAGE')
  await act(async () => finish(state()))
  expect(screen.queryByText('OLD-WAGE-09')).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})

it('按所选月份重新读取原工资版本，不把全年清单当成该月记录', async () => {
  render(panel()); await screen.findByText('OLD-WAGE-09')
  vi.mocked(api.get).mockResolvedValue(state([wage()], { month: 9 }) as never)
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '原件位置月份' }).closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('9月', { selector: '.ant-select-item-option-content' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(`/v1/hr/employees/3/legacy-payroll-document-links?year=${YEAR}&month=9&page=1&page_size=20`))
  await screen.findByText('OLD-WAGE-09'); expect(api.post).not.toHaveBeenCalled()
})
