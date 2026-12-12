import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { AppShell } from '../components/AppShell'
import OvertimeRulePage from '../pages/OvertimeRulePage'
import { attendanceOptionsApi } from '../api/attendanceOptions'
import { loadEmployeeCandidates } from '../api/employeeCandidates'
import { api, orgApi, type CurrentUser } from '../api/client'
import { hrApi } from '../api/hr'
import { schedulingApi, type OvertimeRuleRow } from '../api/scheduling'
import { permissionText } from '../utils/user-text'
import { overtimeRuleTestManager } from './attendanceTestRender'

vi.mock('../api/employeeCandidates', () => ({ loadEmployeeCandidates: vi.fn() }))
vi.mock('../components/AttendanceCapabilityNotice', () => ({ AttendanceCapabilityNotice: () => null }))
// 存档自身的公司范围、重算权限在 attendance-access / company-attendance-scope 中单独检查。
vi.mock('../components/RuleVersionPanel', () => ({ RuleVersionPanel: ({ sources }: { sources: { name: string }[] }) => <div data-testid="archive-sources">{sources.map(x => x.name).join('、')}</div> }))
const manager: CurrentUser = { ...overtimeRuleTestManager, permissions: ['attendance:overtime_rule_manage'] }
const row = (id: number, can_manage?: boolean, status = 'active'): OvertimeRuleRow => ({
  id, can_manage, status, code: `rule_${id}`, name: `规则${id}`, rule_type: 'workday',
  min_minutes: 30, round_minutes: 30, step_minutes: 30, pay_mode: 'ot_pay', ratio: 1.5,
  compensatory_ratio: 1, need_approval: true, remark: null, scope_type: 'employee', scope_values: [7],
} as OvertimeRuleRow)
const page = (user: CurrentUser) => <App><OvertimeRulePage user={user} /></App>
beforeEach(() => {
  vi.spyOn(schedulingApi, 'overtimeRules').mockResolvedValue([row(1, true), row(2, false), row(3), row(4, true, 'disabled')])
  vi.spyOn(attendanceOptionsApi, 'load').mockResolvedValue({ departments: [{ id: 11, name: '可管理部门' }], positions: [{ id: 22, name: '可管理职位' }] })
  vi.mocked(loadEmployeeCandidates).mockResolvedValue([{ id: 7, name: '本范围员工（E7）' }])
  vi.spyOn(orgApi, 'listDepartments')
  vi.spyOn(hrApi, 'listPositions')
  vi.spyOn(schedulingApi, 'createOvertimeRule').mockResolvedValue({ id: 9, message: '已保存' })
  vi.spyOn(schedulingApi, 'updateOvertimeRule').mockResolvedValue({ id: 1, message: '已保存' })
  vi.spyOn(schedulingApi, 'enableOvertimeRule').mockResolvedValue({ id: 4, message: '已启用' })
  vi.spyOn(schedulingApi, 'disableOvertimeRule').mockResolvedValue({ message: '已停用' })
  vi.spyOn(api, 'get')
})
afterEach(() => { cleanup(); Modal.destroyAll(); vi.restoreAllMocks() })

it.each([
  ['只读考勤', ['attendance:read']],
  ['排班维护', ['attendance:read', 'attendance:write']],
  ['排班及重算', ['attendance:write', 'attendance:calculate']],
])('%s不能代替加班管理专权，也不读取管理名单', async (_, permissions) => {
  render(page({ ...manager, permissions }))
  await screen.findByText('规则1')
  expect(screen.getByText('规则2')).toBeInTheDocument()
  expect(screen.queryAllByRole('button', { name: /新增规则|^编辑$|^启用$|^停用$/ })).toHaveLength(0)
  expect(attendanceOptionsApi.load).not.toHaveBeenCalled()
  expect(loadEmployeeCandidates).not.toHaveBeenCalled()
  expect(screen.queryByTestId('archive-sources')).not.toBeInTheDocument()
})

it.each([false, true])('专权可独立维护；服务器未确认的行保持只读（管理员=%s）', async is_super => {
  render(page({ ...manager, is_super }))
  await waitFor(() => expect(screen.getByRole('button', { name: /新增规则/ })).toBeEnabled())
  for (const name of ['规则2', '规则3']) {
    const tr = screen.getByText(name).closest('tr')!
    expect(within(tr).queryAllByRole('button')).toHaveLength(0)
  }
  expect(within(screen.getByText('规则1').closest('tr')!).getByRole('button', { name: '编辑' })).toBeEnabled()
  fireEvent.click(within(screen.getByText('规则4').closest('tr')!).getByRole('button', { name: '启用' }))
  await waitFor(() => expect(schedulingApi.enableOvertimeRule).toHaveBeenCalledWith(4))
  expect(screen.getByTestId('archive-sources')).toHaveTextContent('规则1、规则4')
  expect(orgApi.listDepartments).not.toHaveBeenCalled()
  expect(hrApi.listPositions).not.toHaveBeenCalled()
})

it('受限范围专权可维护本范围，但不能加载公司存档', async () => {
  render(page({ ...manager, data_scope_unrestricted: false }))
  await waitFor(() => expect(screen.getByRole('button', { name: /新增规则/ })).toBeEnabled())
  expect(screen.queryByTestId('archive-sources')).not.toBeInTheDocument()
  expect(screen.getByText('只有获授权的考勤管理员可以维护公司加班规则存档')).toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalled()
})

it('受限范围新增必须选范围，切换层级会清除旧选择', async () => {
  render(page({ ...manager, data_scope_unrestricted: false }))
  await waitFor(() => expect(screen.getByRole('button', { name: /新增规则/ })).toBeEnabled(), { timeout: 10000 })
  fireEvent.click(screen.getByRole('button', { name: /新增规则/ }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.change(within(dialog).getByLabelText('编码'), { target: { value: 'scope_rule' } })
  fireEvent.change(within(dialog).getByLabelText('规则名称'), { target: { value: '指定部门规则' } })
  fireEvent.click(within(dialog).getByRole('button', { name: /^保\s*存$/ }))
  expect(await within(dialog).findByText('请选择这条规则适用的员工、职位或直属部门', {}, { timeout: 10000 })).toBeInTheDocument()
  expect(schedulingApi.createOvertimeRule).not.toHaveBeenCalled()
  fireEvent.mouseDown(within(dialog).getByLabelText('范围对象（规则存档必须选择）'))
  fireEvent.click(await screen.findByText('可管理部门', { selector: '.ant-select-item-option-content' }, { timeout: 10000 }))
  fireEvent.mouseDown(within(dialog).getByLabelText('适用范围'))
  fireEvent.click(await screen.findByText('按职位', { selector: '.ant-select-item-option-content' }, { timeout: 10000 }))
  expect(within(dialog).queryByText('可管理部门')).not.toBeInTheDocument()
  fireEvent.click(within(dialog).getByRole('button', { name: /^保\s*存$/ }))
  expect(await within(dialog).findByText('请选择这条规则适用的员工、职位或直属部门', {}, { timeout: 10000 })).toBeInTheDocument()
  expect(schedulingApi.createOvertimeRule).not.toHaveBeenCalled()
  fireEvent.mouseDown(within(dialog).getByLabelText('范围对象（规则存档必须选择）'))
  fireEvent.click(await screen.findByText('可管理职位', { selector: '.ant-select-item-option-content' }, { timeout: 10000 }))
  fireEvent.click(within(dialog).getByRole('button', { name: /^保\s*存$/ }))
  await waitFor(() => expect(schedulingApi.createOvertimeRule).toHaveBeenCalledWith(expect.objectContaining({ scope_type: 'position', scope_values: [22] })), { timeout: 10000 })
}, 120000)

it('名单失败不请求人事档案补充，也不开放维护', async () => {
  vi.mocked(loadEmployeeCandidates).mockRejectedValue(new Error('名单暂不可用'))
  render(page(manager))
  await screen.findByText('加载失败')
  expect(screen.getByRole('button', { name: /新增规则/ })).toBeDisabled()
  expect(screen.queryByTestId('archive-sources')).not.toBeInTheDocument()
  expect(orgApi.listDepartments).not.toHaveBeenCalled()
  expect(hrApi.listPositions).not.toHaveBeenCalled()
})

it('刷新后行权限收回，旧停用确认不能继续提交', async () => {
  render(page(manager))
  await screen.findByText('规则1')
  fireEvent.click(within(screen.getByText('规则1').closest('tr')!).getByRole('button', { name: '停用' }))
  const dialog = await screen.findByRole('dialog')
  vi.mocked(schedulingApi.overtimeRules).mockResolvedValue([row(1, false)])
  fireEvent.click(screen.getByRole('button', { name: /刷新/ }))
  await waitFor(() => expect(screen.queryByText('规则4')).not.toBeInTheDocument())
  fireEvent.click(within(dialog).getByRole('button', { name: /^停\s*用$/ }))
  expect(schedulingApi.disableOvertimeRule).not.toHaveBeenCalled()
})

it('专权撤回会关闭编辑表单，恢复后不沿用旧输入', async () => {
  const r = render(page(manager))
  await waitFor(() => expect(screen.getByRole('button', { name: /新增规则/ })).toBeEnabled())
  fireEvent.click(within(screen.getByText('规则1').closest('tr')!).getByRole('button', { name: '编辑' }))
  await screen.findByRole('dialog')
  r.rerender(page({ ...manager, permissions: ['attendance:read', 'attendance:write'] }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  r.rerender(page(manager))
  await screen.findByText('规则1')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(schedulingApi.updateOvertimeRule).not.toHaveBeenCalled()
})

it('仅加班专权的菜单只增加加班规则，不连带开放排班和其他设置', async () => {
  render(<MemoryRouter initialEntries={['/attendance/overtime-rules']}><AppShell user={manager} onLogout={() => {}}><span>页面</span></AppShell></MemoryRouter>)
  expect(await screen.findByRole('link', { name: '加班规则' })).toHaveAttribute('href', '/attendance/overtime-rules')
  expect(screen.queryByRole('link', { name: '排班与请假' })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '考勤设置' })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '考勤日报' })).not.toBeInTheDocument()
})

it('权限提示说清需要加班规则管理权限', () => {
  expect(permissionText('attendance:overtime_rule_manage')).toBe('加班规则的管理权限')
})

it('旧并用规则可查看和编辑但不能直接启用，编辑时必须另选一种',async()=>{
  vi.mocked(schedulingApi.overtimeRules).mockResolvedValue([{...row(8,true,'disabled'),pay_mode:'both',rule_type:'restday'}])
  render(page(manager))
  const tableRow = (await screen.findByText('规则8')).closest('tr')!
  expect(within(tableRow).getByText('旧规则：同时付费和转调休（仅供查阅）')).toBeInTheDocument()
  expect(within(tableRow).queryByRole('button',{name:'启用'})).not.toBeInTheDocument()
  const edit = within(tableRow).getByRole('button',{name:'编辑'})
  await waitFor(()=>expect(edit).toBeEnabled());fireEvent.click(edit)
  const dialog = await screen.findByRole('dialog')
  await within(dialog).findByText('旧规则同时设置了两种补偿。保存前请选定一种。')
  fireEvent.mouseDown(within(dialog).getByLabelText('补偿方式'))
  expect(await screen.findByText('转调休',{selector:'.ant-select-item-option-content'})).toBeInTheDocument()
  expect(screen.queryByText(/同时付费|加班费 *\+ *调休/,{selector:'.ant-select-item-option-content'})).not.toBeInTheDocument()
  expect(schedulingApi.enableOvertimeRule).not.toHaveBeenCalled()
})

it('设置规则时按所选计时方式提示审批、打卡和适用日期', async () => {
  render(page(manager))
  const add = await screen.findByRole('button', { name: /新增规则/ })
  await waitFor(() => expect(add).toBeEnabled())
  fireEvent.click(add)
  const dialog = within(await screen.findByRole('dialog'))
  expect(dialog.getByText(/分别至少为 1.5、2 和 3 倍/)).toBeInTheDocument()
  fireEvent.click(dialog.getByRole('tab', { name: '时长判定' }))
  expect(await dialog.findByText(/当天计时以审批为依据/)).toHaveTextContent('扣除排班的工作和休息时段')

  const selectMode = async (label: string) => {
    fireEvent.mouseDown(dialog.getByLabelText('时长判定方式'))
    fireEvent.click(await screen.findByText(label, { selector: '.ant-select-item-option-content' }))
  }
  await selectMode('按审批与打卡重合的时段')
  expect(await dialog.findByText(/只计批准时段与有效打卡重合的部分/)).toBeInTheDocument()
  expect(dialog.getByText(/启用计时时请关闭/)).toBeInTheDocument()
  await selectMode('审批与打卡时长取较短')
  expect(await dialog.findByText(/各自合计后取较短/)).toHaveTextContent('两段可以不重合')
  await selectMode('仅按打卡')
  expect(await dialog.findByText(/关闭审批。只用于当天班次和当天打卡/)).toHaveTextContent('跨夜请使用需审批的方式')
  fireEvent.click(dialog.getByRole('tab', { name: '归属日与类型' }))
  expect(await dialog.findByText(/周一 22:00 到周二 02:00 的加班归周一/)).toHaveTextContent('核对相邻日期的排班和打卡')
  expect(schedulingApi.createOvertimeRule).not.toHaveBeenCalled()
}, 90000)
