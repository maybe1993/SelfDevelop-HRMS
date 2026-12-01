import type { ReactNode } from 'react'
import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import dayjs from 'dayjs'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import type { NativeSources } from '../api/annual-opening-sources'
import type { OpeningReview, OpeningReviewCreate, OpeningReviewState } from '../api/annual-opening-reviews'
import AnnualOpeningReviews from '../components/AnnualOpeningReviews'
import { RoleAccessProvider } from '../components/RoleAccess'
import SalaryProfilesPage from '../pages/SalaryProfilesPage'

configure({ asyncUtilTimeout: 90000 })
const year = dayjs().year(), hash = (v: string) => v.repeat(64)
const who = (write = true, visible = true): CurrentUser => ({ user_id: 2, employee_id: 11, username: '合成薪资经办', roles: ['configured'],
  permissions: write ? ['payroll:read', 'salary:write'] : ['payroll:read'], field_visibility: visible ? { 'payroll:view_amount': { payroll: 'visible' } } : {} })
function row(version = 1, amount = '0.00'): OpeningReview {
  return { id: 500 + version, year, version, plan_id: 21, plan_digest: hash('a'), opening_digest: hash('c'),
    digest: version.toString(16).padStart(64, '0'), previous_id: version === 1 ? null : 499 + version,
    previous_digest: version === 1 ? null : (version - 1).toString(16).padStart(64, '0'), request_key: 'saved-' + version,
    reason: `第${version}次核对说明`, created_by: 2, created_at: `${year}-12-01T08:00:00.123456+00:00`,
    opening: { through_period: `${year}-11`, paid_annual: amount }, months: [{ period: `${year}-11`, amount, wage_count: 2 }],
    status: 'CURRENT', message: '原工资与核对记录一致；尚未用于计算工资。', external_documents_pending: false,
    is_current_plan: true, matches_current_opening: true, payroll_integration: false }
}
let saved: OpeningReview[]
function state(write = true, employee = 11, page = 1, items = saved): OpeningReviewState {
  return { employee_id: employee, year, plan_id: 21, plan_version: 1, plan_digest: hash('a'), opening_digest: hash('c'),
    opening: { through_period: `${year}-11`, paid_annual: '0.00' }, native_read_revision: hash('b'),
    expected_previous_digest: items.at(-1)?.digest ?? null, configuration_token: write ? hash('d') : null, can_save: write,
    total: items.length, items: [...items].reverse().slice((page - 1) * 10, page * 10), status: 'REVIEW_REQUIRED',
    external_documents_pending: false, payroll_integration: false, message: '请逐份核对原工资；保存不会发薪。' }
}
function native(employee = 11): NativeSources {
  return { employee_id: employee, year, plan_id: 21, plan_version: 1, plan_digest: hash('a'), native_read_revision: hash('b'),
    opening: { through_period: `${year}-11`, paid_annual: '0.00' }, status: 'REVIEW_REQUIRED', wage_count: 2,
    read_only: true, confirmation_saved: false, excluded_wages: [], message: '本次读取不保存确认。',
    months: [{ period: `${year}-11`, wages: [
      { detail_id: 77, task_id: 70, period: `${year}-11`, status_label: '已锁定', gross_pay: '1000.0000', net_pay: '994.0000',
        original_tax: { income_tax: '1.0000', si_employee: '2.0000', hf_employee: '3.0000' }, native_snapshot_digest: hash('e'),
        can_select_for_opening: true, can_confirm_no_annual_income: false, annual_item_candidate_ids: [79], candidate_annual_amount: '0.00', no_annual_income: null,
        items: [{ item_id: 78, name: '本单普通工资', amount: '1000.0000', item_type_label: '收入', is_annual_candidate: false, needs_original_detail: false, message: '普通收入保留供核对。' },
          { item_id: 79, name: '本单明确0元的年度款', amount: '0.0000', item_type_label: '收入', is_annual_candidate: true, needs_original_detail: false, message: '0元项目也须明确确认。' }],
        adjustments: [], annual_adoptions: [], issues: [], message: '请核对本单原项目。' },
      { detail_id: 88, task_id: 80, period: `${year}-11`, status_label: '已锁定', gross_pay: '2000.0000', net_pay: '1994.0000',
        original_tax: { income_tax: '1.0000', si_employee: '2.0000', hf_employee: '3.0000' }, native_snapshot_digest: hash('f'),
        can_select_for_opening: true, can_confirm_no_annual_income: true, annual_item_candidate_ids: [], candidate_annual_amount: null, no_annual_income: null,
        items: [{ item_id: 89, name: '另一份普通工资', amount: '2000.0000', item_type_label: '收入', is_annual_candidate: false, needs_original_detail: false, message: '有无年度款需HR明确核对。' }],
        adjustments: [], annual_adoptions: [], issues: [], message: '请逐项核对，本单不自动当作0。' },
    ] }] }
}
const wrap = (child: ReactNode, user = who()) => <ConfigProvider locale={zhCN}><App><RoleAccessProvider user={user} read="payroll:read" permission="salary:write" writeField={{ code: 'payroll:view_amount', context: 'payroll' }}>{child}</RoleAccessProvider></App></ConfigProvider>
const component = (user = who(), employee = 11) => wrap(<AnnualOpeningReviews employee={employee} />, user)
function accepted(body: OpeningReviewCreate, idempotent = false) {
  const item = { ...row(), request_key: body.request_key, reason: body.reason, plan_id: body.plan_id,
    plan_digest: body.plan_digest, previous_digest: body.expected_previous_digest }
  item.months[0].wage_count = body.confirmations.length
  saved = [item]
  return { id: item.id, idempotent, review: item, payroll_integration: false, message: '核对已保存，原工资保留。' }
}
beforeEach(() => {
  saved = []
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/v1/staff-options/salary-profiles')) return { total: 1, items: [{ id: 11, name: '合成员工', employee_no: 'S11' }] } as never
    if (path.includes('/salary-profiles?')) return { employee_id: 11, total: 1, configuration_token: hash('9'), items: [{ id: 31, employee_id: 11,
      effective_from: `${year}-11-01`, monthly_salary: '10000.00', annual_salary: null, monthly_payout_ratio: '1', annual_payout_mode: 'monthly', status: 'active' }] } as never
    if (path.includes('/annual-opening-sources/native?')) return native() as never
    if (path.includes('/annual-opening-sources/reviews?')) return state(true, 11, Number(new URL(path, 'https://example.test').searchParams.get('page'))) as never
    throw new Error('Unexpected path ' + path)
  })
  vi.spyOn(api, 'post').mockImplementation(async (_, body) => accepted(body as OpeningReviewCreate) as never)
  vi.spyOn(api, 'put'); vi.spyOn(api, 'patch'); vi.spyOn(api, 'delete')
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function open() {
  render(component()); await screen.findByText('该员工本年还没有保存逐月核对')
  fireEvent.click(screen.getByRole('button', { name: '开始逐单核对' }))
  const dialog = await screen.findByRole('dialog')
  await within(dialog).findByText('本单明确0元的年度款')
  return dialog
}
function fill(dialog: HTMLElement) {
  fireEvent.click(within(within(dialog).getByRole('group', { name: '工资单77有无年度款' })).getByRole('radio', { name: '确认本单有年度款（含0元项目）' }))
  fireEvent.click(within(within(dialog).getByRole('group', { name: '工资单88有无年度款' })).getByRole('radio', { name: '确认本单无年度款' }))
  for (const id of [77, 88]) {
    fireEvent.change(within(dialog).getByLabelText(`工资单${id}核对说明`), { target: { value: `已核对工资单${id}原项目` } })
    fireEvent.change(within(dialog).getByLabelText(`工资单${id}核对依据`), { target: { value: `本系统工资单${id}` } })
  }
  fireEvent.change(within(dialog).getByLabelText('本次另存说明'), { target: { value: '补齐本年已发来源' } })
}
async function employee(user = who(false)) {
  render(<ConfigProvider locale={zhCN}><App><SalaryProfilesPage user={user} /></App></ConfigProvider>)
  await waitFor(() => expect(screen.getByRole('combobox', { name: '选择员工' })).not.toBeDisabled())
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择员工' }))
  fireEvent.click(await screen.findByText('合成员工（S11）', { selector: '.ant-select-item-option-content' }))
  await screen.findByText(`${year}-11-01`)
}

it('薪资档案复用已有选人，只读角色可看逐月历史而不读取确认原件', async () => {
  saved = [row()]; vi.mocked(api.get).mockImplementation(async path => path.includes('/annual-opening-sources/reviews?') ? state(false) as never
    : path.startsWith('/v1/staff-options/') ? { total: 1, items: [{ id: 11, name: '合成员工', employee_no: 'S11' }] } as never
      : { employee_id: 11, total: 1, configuration_token: hash('9'), items: [{ id: 31, employee_id: 11, effective_from: `${year}-11-01`, monthly_salary: '10000.00', annual_salary: null, monthly_payout_ratio: '1', annual_payout_mode: 'monthly', status: 'active' }] } as never)
  await employee(); fireEvent.click(screen.getByRole('button', { name: '逐月来源核对' }))
  await screen.findByText('第1次核对说明')
  expect(screen.queryByRole('button', { name: '开始逐单核对' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '查看记录501的核对明细' }))
  await screen.findByText('原工资与核对记录一致；尚未用于计算工资。')
  expect(screen.queryByText(hash('a'))).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([p]) => p.includes('/annual-opening-sources/native'))).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it('金额隐藏时不显示逐月核对入口，也不请求历史或原工资', async () => {
  await employee(who(true, false))
  expect(screen.queryByRole('button', { name: '逐月来源核对' })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([p]) => p.includes('/annual-opening-sources/'))).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it('HR逐单明确有无年度款，0元项目保留，提交只含当前凭据和原项目编号', async () => {
  const dialog = await open()
  fireEvent.change(within(dialog).getByLabelText('本次另存说明'), { target: { value: '补齐本年已发来源' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新核对' }))
  await within(dialog).findByText('请先确认工资单77有无年度款。')
  expect(api.post).not.toHaveBeenCalled()
  expect(within(within(dialog).getByRole('group', { name: '工资单77有无年度款' })).getByRole('radio', { name: '确认本单无年度款' })).toBeDisabled()
  fill(dialog); fireEvent.click(within(dialog).getByRole('button', { name: '另存新核对' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  const [path, body] = vi.mocked(api.post).mock.calls[0]
  expect(path).toBe(`/v1/hr/employees/11/annual-opening-sources/reviews?year=${year}`)
  expect(body).toMatchObject({ plan_id: 21, plan_digest: hash('a'), expected_configuration_token: hash('d'), native_read_revision: hash('b'), expected_previous_digest: null,
    confirmations: [{ detail_id: 77, item_ids: [79], no_annual_income: false }, { detail_id: 88, item_ids: [], no_annual_income: true }], reason: '补齐本年已发来源' })
  expect(JSON.stringify(body)).not.toMatch(/"amount"|"actor_id"|"normalized"|"historical_wages"/)
  await screen.findByText('补齐本年已发来源')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(api.put).not.toHaveBeenCalled(); expect(api.patch).not.toHaveBeenCalled(); expect(api.delete).not.toHaveBeenCalled()
})

it.each(['PENDING_EXTERNAL_DOCUMENTS', 'NEEDS_ORIGINAL_WAGES', 'NEEDS_REVIEW'] as const)('来源待补时%s保留说明，不开放确认或读取额外原件', async status => {
  const value = { ...state(false), status, external_documents_pending: status === 'PENDING_EXTERNAL_DOCUMENTS', message: status === 'PENDING_EXTERNAL_DOCUMENTS' ? '外部资料仍待补齐可取用原件。' : '原工资资料待补齐，不能按0保存。' }
  vi.mocked(api.get).mockResolvedValue(value as never)
  render(component()); await screen.findByText(value.message)
  expect(screen.getByRole('button', { name: '开始逐单核对' })).toBeDisabled()
  expect(vi.mocked(api.get).mock.calls.some(([p]) => p.includes('/annual-opening-sources/native'))).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it('表单过期清除旧确认，重新读取后必须再次逐单核对', async () => {
  const dialog = await open(); fill(dialog)
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, { code: 'ANNUAL_OPENING_SOURCES_CHANGED', message: '原工资已变化，请重新读取后核对。' }))
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新核对' }))
  await within(dialog).findByText('原工资已变化，请重新读取后核对。')
  expect(within(dialog).getByRole('button', { name: '另存新核对' })).toBeDisabled()
  fireEvent.click(within(dialog).getByRole('button', { name: '重新读取再核对' }))
  await within(dialog).findByText('本单明确0元的年度款')
  expect(within(dialog).getByLabelText('本次另存说明')).toHaveValue('')
  expect(within(within(dialog).getByRole('group', { name: '工资单77有无年度款' })).getByRole('radio', { name: '确认本单有年度款（含0元项目）' })).not.toBeChecked()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('网络中断后重试同一次提交，保持编号和原确认内容', async () => {
  const dialog = await open(); fill(dialog)
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(0, { code: 'NETWORK_UNAVAILABLE', message: '' }))
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新核对' }))
  await within(dialog).findByText('暂时无法确认提交结果')
  expect(within(dialog).getByLabelText('本次另存说明')).toBeDisabled()
  vi.mocked(api.post).mockImplementation(async (_, body) => accepted(body as OpeningReviewCreate, true) as never)
  fireEvent.click(within(dialog).getByRole('button', { name: '重试本次提交' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2))
  expect(vi.mocked(api.post).mock.calls[0][1]).toEqual(vi.mocked(api.post).mock.calls[1][1])
  await screen.findByText('补齐本年已发来源')
})

it('读取确认期间计划发生正常换版，要求重新读取而不混用两个计划', async () => {
  const changed = native(); changed.plan_digest = hash('8')
  vi.mocked(api.get).mockImplementation(async path => path.includes('/native?') ? changed as never : state() as never)
  render(component()); await screen.findByText('该员工本年还没有保存逐月核对')
  fireEvent.click(screen.getByRole('button', { name: '开始逐单核对' }))
  await screen.findByText('计划或原工资已变化，请重新读取后核对。')
  expect(screen.getByRole('button', { name: '另存新核对' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})

it('只读历史正常翻页，不漏掉第11条核对记录', async () => {
  saved = Array.from({ length: 11 }, (_, index) => row(index + 1))
  vi.mocked(api.get).mockImplementation(async path => state(false, 11, Number(new URL(path, 'https://example.test').searchParams.get('page'))) as never)
  render(component(who(false))); await screen.findByText('第11次核对说明')
  fireEvent.click(screen.getByTitle('下一页'))
  await screen.findByText('第1次核对说明')
  expect(api.get).toHaveBeenCalledWith(`/v1/hr/employees/11/annual-opening-sources/reviews?year=${year}&page=2&page_size=10`)
  expect(api.post).not.toHaveBeenCalled()
})

it('切换员工时清空旧结果，上一位的迟到响应不恢复旧金额', async () => {
  let finish!: (v: OpeningReviewState) => void
  const old = row(1, '987.65'), fresh = row(1, '222.22')
  vi.mocked(api.get).mockImplementation(async path => path.includes('/employees/11/') ? await new Promise<OpeningReviewState>(resolve => { finish = resolve }) as never
    : { ...state(false, 22, 1, [fresh]), opening: fresh.opening } as never)
  const view = render(component(who(false))); await screen.findByText('正在读取核对历史，请稍候…')
  view.rerender(component(who(false), 22)); await screen.findByText(/已发年度款222.22元/)
  await act(async () => finish({ ...state(false, 11, 1, [old]), opening: old.opening }))
  expect(screen.queryByText(/987.65/)).not.toBeInTheDocument()
  expect(screen.getByText(/已发年度款222.22元/)).toBeInTheDocument()
})


it('已用于年度工资的原单只供查看，本次只提交尚待核对的工资', async () => {
  const value = native(), used = value.months[0].wages[1]
  used.can_select_for_opening = false; used.can_confirm_no_annual_income = false
  used.annual_adoptions = [{ record_id: 901, period: `${year}-11`, concentrated_amount: '0.00', snapshot_matches: true, message: '本单已用于年度工资。' }]
  vi.mocked(api.get).mockImplementation(async path => path.includes('/native?') ? value as never : state() as never)
  const dialog = await open()
  expect(within(dialog).queryByRole('group', { name: '工资单88有无年度款' })).not.toBeInTheDocument()
  expect(within(dialog).getByText('本单仅供查看，不重复计入本次补录。')).toBeInTheDocument()
  fireEvent.click(within(within(dialog).getByRole('group', { name: '工资单77有无年度款' })).getByRole('radio', { name: '确认本单有年度款（含0元项目）' }))
  fireEvent.change(within(dialog).getByLabelText('工资单77核对说明'), { target: { value: '已核对本单全部年度项目' } })
  fireEvent.change(within(dialog).getByLabelText('工资单77核对依据'), { target: { value: '本单原收入项目' } })
  fireEvent.change(within(dialog).getByLabelText('本次另存说明'), { target: { value: '只补本次尚待核对来源' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '另存新核对' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
  expect((vi.mocked(api.post).mock.calls[0][1] as OpeningReviewCreate).confirmations.map(c => c.detail_id)).toEqual([77])
})

it('金额显示关闭后清空旧资料，迟到响应不恢复原金额', async () => {
  let finish!: (value: OpeningReviewState) => void
  vi.mocked(api.get).mockImplementation(async () => await new Promise<OpeningReviewState>(resolve => { finish = resolve }) as never)
  const view = render(component()); await screen.findByText('正在读取核对历史，请稍候…')
  const before = vi.mocked(api.get).mock.calls.length
  view.rerender(component(who(true, false)))
  await act(async () => finish(state()))
  expect(screen.getByText('当前账号不能查看工资金额，无法读取逐月核对。请联系管理员核对显示权限。')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '开始逐单核对' })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledTimes(before); expect(api.post).not.toHaveBeenCalled()
})


it('关闭正在读取的核对表单后，晚到原工资不会重新打开表单', async () => {
  let finish!: (value: NativeSources) => void
  vi.mocked(api.get).mockImplementation(async path => path.includes('/native?')
    ? await new Promise<NativeSources>(resolve => { finish = resolve }) as never : state() as never)
  render(component()); await screen.findByText('该员工本年还没有保存逐月核对')
  fireEvent.click(screen.getByRole('button', { name: '开始逐单核对' }))
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(typeof finish).toBe('function'))
  fireEvent.click(within(dialog).getByRole('button', { name: /^取\s*消$/ }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  await act(async () => finish(native()))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(api.post).not.toHaveBeenCalled()
})
