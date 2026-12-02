import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { hrApi, type EmployeeDetail, type PersonnelEffect, type RosterItem } from '../api/hr'
import { portalApi } from '../api/portal'
import PortalPage from '../pages/PortalPage'
import HrRosterPage from '../pages/HrRosterPage'
import { PersonnelRequestResult } from '../components/PersonnelRequestResult'
import { PersonnelEffectsPanel } from '../components/PersonnelEffectsPanel'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['portal:access'], dates = true): CurrentUser => ({ user_id: 3, employee_id: 3, username: '合成离职账号', roles: ['configured'], permissions,
  field_visibility: dates ? { 'employee:view_dates': { personnel: 'visible' } } : {} })
const wrap = (child: React.ReactNode) => <ConfigProvider locale={zhCN}><App>{child}</App></ConfigProvider>
const roster = (changes: Partial<RosterItem> = {}): RosterItem => ({ id: 3, employee_no: 'RESIGN-SAMPLE', name: '合成离职员工', department_id: null,
  department_name: null, position_id: null, position_name: null, status: 'left', status_label: '已离职', hire_date: '2025-01-01', leave_date: '2026-12-20', last_pay_date: null,
  tenure: null, contract: null, phone: null, email: null, gender: null, id_card_masked: null, emergency_contact: null, emergency_phone: null, ...changes })
const request = (changes: Partial<Awaited<ReturnType<typeof portalApi.requestDetail>>> = {}): Awaited<ReturnType<typeof portalApi.requestDetail>> => ({
  instance_id: 81, business_type: 'resign', status: 'approved', form: { last_work_date: '2026-12-20', last_pay_date: '2026-12-31' },
  personnel_effect: { status: 'pending', effective_date: '2026-12-20', last_work_date: '2026-12-20', last_pay_date: '2026-12-31', message: '已批准，按约定日期分别办理。' }, nodes: [], timeline: [], ...changes })
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/attendance/summary') ? {
    period: '2026-12', summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 }, days: [],
  } as never : path.includes('/my/requests/page?') ? { total: 0, page: 1, page_size: 50, items: [] } as never
    : path.includes('/capabilities') ? { items: [] } as never : [] as never)
  vi.spyOn(api, 'post').mockResolvedValue({ message: '已保存' } as never)
  vi.spyOn(portalApi, 'createRequest').mockResolvedValue({ instance_id: 81, status: 'pending', message: '申请已提交' })
  vi.spyOn(portalApi, 'resubmitRequest').mockResolvedValue({ instance_id: 81, status: 'pending', message: '申请已重提' })
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue(request())
  vi.spyOn(hrApi, 'roster').mockResolvedValue({ total: 1, items: [roster()] })
  vi.spyOn(hrApi, 'expiringContracts').mockResolvedValue([])
  vi.spyOn(hrApi, 'personnelEffects').mockResolvedValue({ total: 0, items: [], as_of: '2026-12-01' })
  vi.spyOn(hrApi, 'lifecycle').mockResolvedValue({ employee_id: 3, status_before: 'active', status_after: 'left', status_label: '已离职', message: '已记录两项日期' })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
const fill = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
async function application() {
  render(wrap(<PortalPage user={who()} />))
  fireEvent.click(await screen.findByRole('button', { name: /发起申请/ }))
  const type = await screen.findByRole('combobox', { name: '类型' })
  fireEvent.mouseDown(type.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('离职', { selector: '.ant-select-item-option-content' }))
  fill('标题', '合成离职申请')
}

it.each([{ pay: '2026-12-31' }, { pay: '2026-12-15' }])('员工分别提交最后工作日期及计薪日期$pay，页面不代定先后', async ({ pay }) => {
  await application(); fill('最后工作日期', '2026-12-20'); fill('最后计薪日期', pay); fill('说明（可选）', '分别核对两项日期')
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith({ request_id: expect.any(String), request_type: 'resign', title: '合成离职申请',
    detail: { last_work_date: '2026-12-20', last_pay_date: pay, note: '分别核对两项日期' } }))
})

it('员工没有填最后计薪日期时要求补填，不用工作日期代替', async () => {
  await application(); fill('最后工作日期', '2026-12-20'); fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await screen.findByText('请填写最后计薪日期'); expect(portalApi.createRequest).not.toHaveBeenCalled()
})

it.each([{ form: { effective_date: '2026-12-20', note: '旧离职单' }, work: '' }, { form: { last_work_date: '2026-12-20', note: '旧离职单' }, work: '2026-12-20' }])('旧离职单重提必须补明确双日期，不猜最后计薪日期：$work', async ({ form, work }) => {
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ status: 'rejected', can_resubmit: true, form, personnel_effect: null }))
  const saved = vi.fn(); render(wrap(<PersonnelRequestResult id={81} kind="resign" intent="resubmit" onClose={() => {}} onSaved={saved} />))
  expect(await screen.findByLabelText('最后工作日期')).toHaveValue(work)
  expect(screen.getByLabelText('最后计薪日期')).toHaveValue('')
  fireEvent.click(screen.getByRole('button', { name: '重新提交审批' })); await screen.findByText('请填写最后计薪日期')
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
  fill('最后工作日期', '2026-12-20'); fill('最后计薪日期', '2026-12-31')
  fireEvent.click(screen.getByRole('button', { name: '重新提交审批' }))
  await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(81, { last_work_date: '2026-12-20', last_pay_date: '2026-12-31', note: '旧离职单' }))
  await waitFor(() => expect(saved).toHaveBeenCalledOnce())
})

it('员工从我的申请打开待批离职单，回看分别填写的未来日期', async () => {
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ status: 'pending', personnel_effect: null }))
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50,
    items: [{ instance_id: 81, business_type: 'resign', title: '未来离职安排', status: 'pending', submitted_at: null }] })
  render(wrap(<PortalPage user={who()} />)); fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看离职安排' }))
  await screen.findByText('最后工作日期：2026-12-20'); expect(screen.getByText('最后计薪日期：2026-12-31')).toBeInTheDocument()
  expect(screen.getByText(/工资按员工原工资方案算到最后计薪日当天。最后计薪日的次日，原账号停用，工资明细由 HR 提供/)).toBeInTheDocument(); expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})

it.each([true, false])('员工查看已驳回的离职安排始终只读，原单允许重提为 %s', async allowed => {
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ status: 'rejected', can_resubmit: allowed, personnel_effect: null }))
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50,
    items: [{ instance_id: 81, business_type: 'resign', title: '核对离职安排', status: 'rejected', can_resubmit: allowed, submitted_at: null }] })
  render(wrap(<PortalPage user={who()} />))
  fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看离职安排' }))
  await screen.findByText('最后工作日期：2026-12-20')
  expect(screen.getByText('最后计薪日期：2026-12-31')).toBeInTheDocument()
  expect(screen.queryByLabelText('最后计薪日期')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '重新提交审批' })).not.toBeInTheDocument()
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})

it.each([
  { kind: 'regular' as const, status: 'rejected', allowed: undefined },
  { kind: 'transfer' as const, status: 'rejected', allowed: false },
  { kind: 'resign' as const, status: 'approved', allowed: true },
])('列表还能重提时，打开申请后按最新办理情况核对 $kind', async ({ kind, status, allowed }) => {
  const reason = '这份申请的办理情况已更新，请查看原申请。'
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ business_type: kind, status, can_resubmit: allowed, resubmit_message: reason, personnel_effect: null }))
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50,
    items: [{ instance_id: 81, business_type: kind, title: '已退回的人事安排', status: 'rejected', can_resubmit: true, submitted_at: null }] })
  render(wrap(<PortalPage user={who()} />))
  fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '重新提交' }))
  await screen.findByText(reason)
  expect(screen.queryByLabelText('说明')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '重新提交审批' })).not.toBeInTheDocument()
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})

it.each([{ instance_id: 82, business_type: 'resign' }, { instance_id: 81, business_type: 'regular' }])(
  '申请编号或类型与选中单据不符时，不显示日期或提交按钮 %#', async mismatch => {
    vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ ...mismatch, status: 'rejected', can_resubmit: true }))
    render(wrap(<PersonnelRequestResult id={81} kind="resign" intent="resubmit" onClose={vi.fn()} onSaved={vi.fn()} />))
    await screen.findByText('暂时无法核对这份人事申请，请关闭后重新打开。')
    expect(screen.queryByText(/2026-12-20/)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('最后工作日期')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重新提交审批' })).not.toBeInTheDocument()
    expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
  })

it.each(['regular', 'transfer'] as const)('员工从原单修改生效日期后重新提交 %s', async kind => {
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ business_type: kind, status: 'rejected', can_resubmit: true,
    form: { effective_date: '2026-12-20', department_id: 5, note: '原申请说明' }, personnel_effect: null }))
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50,
    items: [{ instance_id: 81, business_type: kind, title: '本人原申请', status: 'rejected', can_resubmit: true, submitted_at: null }] })
  vi.spyOn(portalApi, 'personnelOptions').mockResolvedValue({ departments: [{ id: 5, name: '目标部门' }], positions: [] })
  render(wrap(<PortalPage user={who()} />))
  fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '重新提交' }))
  expect(await screen.findByLabelText('生效日期')).toHaveValue('2026-12-20')
  fill('生效日期', '2026-12-25')
  fireEvent.click(await screen.findByRole('button', { name: '重新提交审批' }))
  await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(81, {
    effective_date: '2026-12-25', note: '原申请说明', ...(kind === 'transfer' ? { department_id: 5, position_id: null } : {}),
  }))
})

it('本人办理记录缺最后计薪日期时明确显示未记录，不回落到其他日期', async () => {
  vi.mocked(portalApi.requestDetail).mockResolvedValue(request({ form: { effective_date: '2026-12-20' }, personnel_effect: {
    status: 'needs_review', effective_date: '2026-12-20', last_work_date: '2026-12-20', last_pay_date: null, message: '旧日期资料需要HR核对。',
  } }))
  render(wrap(<PersonnelRequestResult id={81} kind="resign" intent="view" onClose={() => {}} onSaved={() => {}} />))
  await screen.findByText('最后计薪日期：未记录，请由HR核对')
  expect(screen.getByText('最后工作日期：2026-12-20')).toBeInTheDocument(); expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})

it('HR人事安排明确显示两日期，旧计薪日期缺失仍待核对，原只读限制保留', async () => {
  const base: PersonnelEffect = { id: 1, instance_id: 81, employee_id: 3, employee_name: '离职样本甲', business_type: 'resign', effective_date: '2026-12-20',
    last_work_date: '2026-12-20', last_pay_date: '2026-12-31', status: 'needs_review', target_department_name: null, target_position_name: null,
    message: '请核对两项日期', cancellation_reason: null, can_apply: false, can_cancel: true }
  vi.mocked(hrApi.personnelEffects).mockResolvedValue({ total: 2, as_of: '2026-12-01', items: [base, { ...base, id: 2, employee_name: '旧离职样本乙', last_pay_date: null }] })
  render(wrap(<RoleAccessProvider user={who(['employee:read'])} permission="employee:write" read="employee:read"><PersonnelEffectsPanel onApplied={() => {}} /></RoleAccessProvider>))
  const row = (await screen.findByText('离职样本甲')).closest('tr')!
  expect(within(row).getByText('2026-12-20')).toBeInTheDocument(); expect(within(row).getByText('2026-12-31')).toBeInTheDocument()
  expect(screen.getByText('未记录，请由HR核对')).toBeInTheDocument(); expect(screen.queryByRole('button', { name: '取消安排' })).not.toBeInTheDocument()
})

it('HR花名册及详情显示旧工作日期，缺计薪日期不自动补齐', async () => {
  const original = roster()
  vi.spyOn(hrApi, 'employeeDetail').mockResolvedValue({ ...original, profile: { gender: null, birth_date: null, phone: null, email: null, address: null,
    emergency_contact: null, emergency_phone: null, id_card_masked: null, previous_employer: null, remark: null }, contracts: [], lifecycle: [] } as EmployeeDetail)
  render(wrap(<HrRosterPage user={who(['employee:read'])} />))
  const row = (await screen.findByText('合成离职员工')).closest('tr')!
  expect(within(row).getByText('2026-12-20')).toBeInTheDocument(); expect(within(row).getByText('未记录，请由HR核对')).toBeInTheDocument()
  fireEvent.click(within(row).getByRole('button', { name: /详情/ }))
  await screen.findByRole('dialog', { name: '合成离职员工（RESIGN-SAMPLE）' })
  expect(screen.getAllByText('未记录，请由HR核对')).toHaveLength(2)
})

it('HR直接办理须分别填两日期，工作日期仍以effective_date发送', async () => {
  vi.mocked(hrApi.roster).mockResolvedValue({ total: 1, items: [roster({ status: 'active', status_label: '在职', leave_date: null, name: '合成在职员工' })] })
  render(wrap(<HrRosterPage user={who(['employee:read', 'employee:write'])} />))
  fireEvent.click(await screen.findByRole('button', { name: /^离\s*职$/ }))
  fireEvent.click(await screen.findByRole('button', { name: '确认离职' }))
  await screen.findByRole('dialog', { name: '离职：合成在职员工' })
  const date = (label: string, value: string) => { const input = screen.getByLabelText(label); fireEvent.change(input, { target: { value } }); fireEvent.keyDown(input, { key: 'Enter', code: 'Enter', keyCode: 13 }); fireEvent.blur(input) }
  const past = dayjs().subtract(2, 'day').format('YYYY-MM-DD')
  date('最后工作日期', past); fill('原因说明', '按实际安排分别核定')
  fireEvent.click(screen.getByRole('button', { name: /^确\s*认$/ })); await screen.findByText('请选择最后计薪日期'); expect(hrApi.lifecycle).not.toHaveBeenCalled()
  date('最后计薪日期', '2026-12-31'); fireEvent.click(screen.getByRole('button', { name: /^确\s*认$/ }))
  await waitFor(() => expect(hrApi.lifecycle).toHaveBeenCalledWith(3, { action: 'resign', effective_date: past, last_pay_date: '2026-12-31',
    department_id: null, position_id: null, reason: '按实际安排分别核定' }))
})

it.each([{ label: '当天', days: 0 }, { label: '未来', days: 1 }])('HR可直接登记$label离职安排，按返回说明和实际状态显示，不能误报已离职', async ({ days }) => {
  vi.mocked(hrApi.roster).mockResolvedValue({ total: 1, items: [roster({ status: 'active', status_label: '在职', leave_date: null, name: '合成在职员工' })] })
  vi.mocked(hrApi.lifecycle).mockResolvedValue({ employee_id: 3, status_before: 'active', status_after: 'active', status_label: '在职', message: '离职安排已登记，最后工作日当天仍在岗' })
  render(wrap(<HrRosterPage user={who(['employee:read', 'employee:write'])} />))
  fireEvent.click(await screen.findByRole('button', { name: /^离\s*职$/ })); fireEvent.click(await screen.findByRole('button', { name: '确认离职' }))
  await screen.findByRole('dialog', { name: '离职：合成在职员工' })
  const date = (name: string, value: string) => { const input = screen.getByLabelText(name); fireEvent.change(input, { target: { value } }); fireEvent.keyDown(input, { key: 'Enter', code: 'Enter', keyCode: 13 }); fireEvent.blur(input) }
  const today = new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().slice(0, 10)
  const work = dayjs(today).add(days, 'day').format('YYYY-MM-DD')
  date('最后工作日期', work); date('最后计薪日期', '2026-12-31'); fill('原因说明', 'HR提前登记离职安排')
  fireEvent.click(screen.getByRole('button', { name: /^确\s*认$/ }))
  await waitFor(() => expect(hrApi.lifecycle).toHaveBeenCalledWith(3, expect.objectContaining({ effective_date: work, last_pay_date: '2026-12-31' })))
  const result = await screen.findByTestId('personnel-lifecycle-result')
  expect(within(result).getByText('离职安排已登记，最后工作日当天仍在岗')).toBeInTheDocument()
  expect(within(result).getByText('保存后员工状态：在职')).toBeInTheDocument(); expect(within(result).queryByText(/已离职/)).not.toBeInTheDocument()
})

it('人事日期隐藏时两日期保持隐藏，不提供直接离职操作', async () => {
  vi.mocked(hrApi.roster).mockResolvedValue({ total: 1, items: [roster({ status: 'active', last_pay_date: '2026-12-31' })] })
  render(wrap(<HrRosterPage user={who(['employee:read', 'employee:write'], false)} />))
  await screen.findByText('合成离职员工')
  expect(screen.queryByText('2026-12-31')).not.toBeInTheDocument(); expect(screen.queryByText('2026-12-20')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^离\s*职$/ })).not.toBeInTheDocument(); expect(hrApi.lifecycle).not.toHaveBeenCalled()
})

it.each([true, false])('人事变动记录分清离职登记和实际离职，并按查看权限显示原记录日期 %s', async (dates) => {
  const original = roster({ leave_date: '2026-12-20', last_pay_date: '2026-12-31' })
  vi.spyOn(hrApi, 'employeeDetail').mockResolvedValue({
    ...original, profile: { gender: null, birth_date: null, phone: null, email: null, address: null,
      emergency_contact: null, emergency_phone: null, id_card_masked: null, previous_employer: null, remark: null }, contracts: [], lifecycle: [
      { action: 'schedule_resign', effective_date: '2026-12-20', last_pay_date: '2026-12-31', status_after: 'active', reason: null },
      { action: 'resign', effective_date: '2024-11-06', last_pay_date: null, status_after: 'left', reason: null },
    ],
  } as EmployeeDetail)
  render(wrap(<HrRosterPage user={who(['employee:read'], dates)} />))
  const row = (await screen.findByText('合成离职员工')).closest('tr')!
  fireEvent.click(within(row).getByRole('button', { name: /详情/ }))
  const planned = (await screen.findByText('已登记离职安排')).closest('tr')!
  expect(within(planned).getByText('办理后状态：在职')).toBeInTheDocument()
  expect(within(planned).getByText('最后工作日期：' + (dates ? '2026-12-20' : '已隐藏'))).toBeInTheDocument()
  expect(within(planned).getByText('最后计薪日期：' + (dates ? '2026-12-31' : '已隐藏'))).toBeInTheDocument()
  const old = screen.getByText('办理后状态：已离职').closest('tr')!
  expect(within(old).getByText('离职')).toBeInTheDocument()
  expect(within(old).getByText('最后计薪日期：' + (dates ? '未记录，请由HR核对' : '已隐藏'))).toBeInTheDocument()
  expect(screen.queryByText('schedule_resign')).not.toBeInTheDocument()
})
