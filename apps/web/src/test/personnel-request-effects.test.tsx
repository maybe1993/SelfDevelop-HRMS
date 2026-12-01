import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { portalApi } from '../api/portal'
import { hrApi, type PersonnelEffect } from '../api/hr'
import PortalPage from '../pages/PortalPage'
import HrRosterPage from '../pages/HrRosterPage'
import { PersonnelEffectsPanel } from '../components/PersonnelEffectsPanel'
import { RoleAccessProvider } from '../components/RoleAccess'

configure({ asyncUtilTimeout: 90000 })
const who = (permissions = ['portal:access']): CurrentUser => ({ user_id: 3, employee_id: 3, username: '合成人事员工', roles: ['configured'], permissions,
  field_visibility: { 'employee:view_dates': { personnel: 'visible' } } })
const effect = (changes: Partial<PersonnelEffect> = {}): PersonnelEffect => ({ id: 81, instance_id: 82, employee_id: 31, employee_name: '合成已离职员工',
  business_type: 'transfer', effective_date: '2026-12-20', status: 'needs_review', target_department_name: '调入部门', target_position_name: null,
  message: '员工已离职，这项安排暂未生效，请HR核对。', cancellation_reason: null, can_apply: false, can_cancel: false, ...changes })
const wrap = (child: React.ReactNode) => <ConfigProvider locale={zhCN}><App>{child}</App></ConfigProvider>
const applied = vi.fn()
const panel = (permissions = ['employee:read', 'employee:write']) => wrap(<RoleAccessProvider user={who(permissions)} read="employee:read" permission="employee:write">
  <PersonnelEffectsPanel onApplied={applied} /></RoleAccessProvider>)
beforeEach(() => {
  applied.mockClear()
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/attendance/summary') ? {
    period: '2026-12', summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 }, days: [],
  } as never : path.includes('/my/requests/page?') ? { total: 0, page: 1, page_size: 50, items: [] } as never
    : path.includes('/capabilities') ? { items: [] } as never
    : path.startsWith('/v1/hr/roster?') ? { total: 0, items: [] } as never : [] as never)
  vi.spyOn(api, 'post').mockResolvedValue({ message: '已保存' } as never)
  vi.spyOn(portalApi, 'createRequest').mockResolvedValue({ instance_id: 82, status: 'pending', message: '申请已提交' })
  vi.spyOn(portalApi, 'personnelOptions').mockImplementation(async department => ({
    departments: [{ id: 22, name: '研发部' }, { id: 23, name: '运营部' }],
    positions: department === 22 ? [{ id: 301, name: '研发专员', department_id: 22 }]
      : department === 23 ? [{ id: 302, name: '运营专员', department_id: 23 }] : [],
  }))
  vi.spyOn(hrApi, 'personnelEffects').mockResolvedValue({ total: 1, as_of: '2026-12-20', items: [effect()] })
  vi.spyOn(hrApi, 'cancelPersonnelEffect')
  vi.spyOn(hrApi, 'applyPersonnelEffect')
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function select(label: string, option: string) {
  const input = screen.getByRole('combobox', { name: label })
  await waitFor(() => expect(input).not.toBeDisabled())
  fireEvent.mouseDown(input.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
}
async function application(type: '转正' | '调动') {
  render(wrap(<PortalPage user={who()} />))
  fireEvent.click(await screen.findByRole('button', { name: /发起申请/ }))
  await screen.findByRole('dialog', { name: '发起申请' })
  await select('类型', type)
  fireEvent.change(screen.getByLabelText('标题'), { target: { value: `${type}申请合成样本` } })
}

it('转正申请提交明确生效日和说明，不请求调动部门岗位', async () => {
  await application('转正')
  fireEvent.change(screen.getByLabelText('生效日期'), { target: { value: '2026-12-20' } })
  fireEvent.change(screen.getByLabelText('说明（可选）'), { target: { value: '请按约定日期办理' } })
  expect(screen.getByText(/到生效日才更新员工档案/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith({ request_id: expect.any(String), request_type: 'regular',
    title: '转正申请合成样本', detail: { effective_date: '2026-12-20', note: '请按约定日期办理' } }))
  expect(portalApi.personnelOptions).not.toHaveBeenCalled()
})

it('转正没有生效日期时提示补填，不提交不完整申请', async () => {
  await application('转正'); fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await screen.findByText('请选择生效日期')
  expect(portalApi.createRequest).not.toHaveBeenCalled()
})

it.each([{ label: '留空保留原岗位', position: false }, { label: '选择新的调入岗位', position: true }])('调动申请$label，提交实际生效日和部门', async ({ position }) => {
  await application('调动')
  fireEvent.change(screen.getByLabelText('生效日期'), { target: { value: '2026-12-20' } })
  await select('调入部门', '研发部')
  await waitFor(() => expect(portalApi.personnelOptions).toHaveBeenCalledWith(22))
  if (position) await select('调入岗位', '研发专员')
  else expect(screen.getByText(/岗位不变可留空/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith({ request_id: expect.any(String), request_type: 'transfer', title: '调动申请合成样本',
    detail: { effective_date: '2026-12-20', department_id: 22, ...(position ? { position_id: 301 } : {}) } }))
})

it('更换调入部门后清除上一个岗位，重新读取候选，留空时不提交旧岗位', async () => {
  await application('调动')
  fireEvent.change(screen.getByLabelText('生效日期'), { target: { value: '2026-12-20' } })
  await select('调入部门', '研发部'); await waitFor(() => expect(portalApi.personnelOptions).toHaveBeenCalledWith(22))
  await select('调入岗位', '研发专员')
  await select('调入部门', '运营部'); await waitFor(() => expect(portalApi.personnelOptions).toHaveBeenCalledWith(23))
  expect(screen.queryByText('研发专员', { selector: '.ant-select-selection-item' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith(expect.objectContaining({ request_type: 'transfer',
    detail: { effective_date: '2026-12-20', department_id: 23 } })))
})

it('HR花名册保留已离职员工的待核对安排和说明，不冒充已生效', async () => {
  render(wrap(<HrRosterPage user={who(['employee:read'])} />))
  await screen.findByText('合成已离职员工')
  expect(screen.getByText('有 1 项转正或调动需要核对，员工档案保留原内容。')).toBeInTheDocument()
  expect(screen.getByText('员工已离职，这项安排暂未生效，请HR核对。')).toBeInTheDocument()
  expect(screen.getByText('2026-12-20')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '办理生效' })).not.toBeInTheDocument()
  expect(hrApi.applyPersonnelEffect).not.toHaveBeenCalled(); expect(hrApi.cancelPersonnelEffect).not.toHaveBeenCalled()
})

it.each([{ label: '只读经办', permissions: ['employee:read'], canCancel: true }, { label: '该项仅允许查看', permissions: ['employee:read', 'employee:write'], canCancel: false }])('$label不显示取消入口', async ({ permissions, canCancel }) => {
  vi.mocked(hrApi.personnelEffects).mockResolvedValue({ total: 1, as_of: '2026-12-20', items: [effect({ can_cancel: canCancel })] })
  render(panel(permissions)); await screen.findByText('合成已离职员工')
  expect(screen.queryByRole('button', { name: '取消安排' })).not.toBeInTheDocument()
  expect(hrApi.cancelPersonnelEffect).not.toHaveBeenCalled()
})

it('取消安排必须填写原因，确认后只提交该安排和去除两端空格的原因', async () => {
  vi.mocked(hrApi.personnelEffects).mockResolvedValue({ total: 1, as_of: '2026-12-20', items: [effect({ can_cancel: true })] })
  render(panel()); fireEvent.click(await screen.findByRole('button', { name: '取消安排' }))
  await screen.findByRole('dialog', { name: '取消合成已离职员工的人事安排？' })
  expect(screen.getByRole('button', { name: '确认取消安排' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('取消原因'), { target: { value: '   ' } })
  expect(screen.getByRole('button', { name: '确认取消安排' })).toBeDisabled(); expect(hrApi.cancelPersonnelEffect).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('取消原因'), { target: { value: '  已核对离职资料，取消原调动  ' } })
  fireEvent.click(screen.getByRole('button', { name: '确认取消安排' }))
  await waitFor(() => expect(hrApi.cancelPersonnelEffect).toHaveBeenCalledWith(81, '已核对离职资料，取消原调动'))
  expect(api.post).toHaveBeenCalledWith('/v1/hr/personnel-effects/81/cancel', { reason: '已核对离职资料，取消原调动' })
  await waitFor(() => expect(applied).toHaveBeenCalledTimes(1)); expect(hrApi.applyPersonnelEffect).not.toHaveBeenCalled()
})

it('允许办理的正常转正安排调用生效入口并刷新HR结果', async () => {
  render(panel()); await screen.findByText('合成已离职员工')
  vi.mocked(hrApi.personnelEffects).mockResolvedValue({ total: 1, as_of: '2026-12-20', items: [effect({ employee_name: '合成待转正员工', business_type: 'regular',
    status: 'pending', message: '已到约定生效日，可办理。', can_apply: true })] })
  await select('人事安排状态', '待生效')
  fireEvent.click(await screen.findByRole('button', { name: '办理生效' }))
  await waitFor(() => expect(hrApi.applyPersonnelEffect).toHaveBeenCalledWith(81))
  expect(api.post).toHaveBeenCalledWith('/v1/hr/personnel-effects/81/apply', {})
  await waitFor(() => expect(applied).toHaveBeenCalledTimes(1)); expect(hrApi.cancelPersonnelEffect).not.toHaveBeenCalled()
})
