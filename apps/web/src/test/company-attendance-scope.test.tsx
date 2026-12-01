import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { CompanyAttendanceNotice } from '../components/CompanyAttendanceScope'
import { api, type CurrentUser } from '../api/client'
import { attendanceTestWriter as writer, overtimeRuleTestManager } from './attendanceTestRender'
import { DayOwnershipPanel } from '../components/DayOwnershipPanel'
import { AttendanceLocksPanel } from '../components/AttendanceLocksPanel'
import { ExemptExecutionPanel } from '../components/ExemptExecutionPanel'
import { TripExecutionPanel } from '../components/TripExecutionPanel'
import { ExemptReviewVersionsPanel } from '../components/ExemptReviewVersionsPanel'
import { PublicAttendancePanel } from '../components/PublicAttendancePanel'
import { SchedulePeriodVersionPanel } from '../components/SchedulePeriodVersionPanel'
import { ScheduleOverlapPanel } from '../components/ScheduleOverlapPanel'
import { PublicOutingRuleVersionsPanel } from '../components/PublicOutingRuleVersionsPanel'
import { ScheduleWeekVersionPanel } from '../components/ScheduleWeekVersionPanel'
import { OutingExecutionPanel } from '../components/OutingExecutionPanel'
import { OvertimeCapVersionPanel } from '../components/OvertimeCapVersionPanel'
import { RuleVersionPanel } from '../components/RuleVersionPanel'
import { ScheduleEditWindowPanel } from '../components/ScheduleEditWindowPanel'
import { ScheduleCalendarVersionPanel } from '../components/ScheduleCalendarVersionPanel'
import { PublicOutingPreviewPanel } from '../components/PublicOutingPreviewPanel'
import { ExemptFullPreviewPanel } from '../components/ExemptFullPreviewPanel'
import { OutingPunchOverlapPanel } from '../components/OutingPunchOverlapPanel'
import { OvertimeCapPreviewPanel } from '../components/OvertimeCapPreviewPanel'
const panels = [DayOwnershipPanel, ExemptExecutionPanel, TripExecutionPanel, ExemptReviewVersionsPanel, PublicAttendancePanel, SchedulePeriodVersionPanel, ScheduleOverlapPanel, PublicOutingRuleVersionsPanel, ScheduleWeekVersionPanel, OutingExecutionPanel, OvertimeCapVersionPanel, RuleVersionPanel, ScheduleEditWindowPanel, ScheduleCalendarVersionPanel, PublicOutingPreviewPanel, ExemptFullPreviewPanel, OutingPunchOverlapPanel, OvertimeCapPreviewPanel, AttendanceLocksPanel]
const props = { employees: [], sources: [], positions: [], departments: [], periods: [], calendars: [], candidatesReady: true, sourceRevision: 'empty' }
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => path.endsWith('/catalog') ? { scenes: [], can_manage: true, can_publish: true } : [] as never)
  vi.spyOn(api, 'post')
})
afterEach(() => { cleanup(); Modal.destroyAll(); vi.restoreAllMocks() })
const denied: [string, CurrentUser | null][] = [
  ['没有账号', null],
  ['仅只读', { ...writer, permissions: ['attendance:read'] }],
  ['部门范围', { ...writer, data_scope_unrestricted: false }],
  ['范围未确认', { ...writer, data_scope_unrestricted: undefined }],
]
it.each(panels.flatMap((Panel, index) => denied.map(([label, user]) => [index, label, Panel, user] as const)))('面板%s：%s不加载公司管理资料或保留操作表单', async (_, __, Panel, user) => {
  render(<App><AttendanceAccessProvider user={user}><Panel {...props} /></AttendanceAccessProvider></App>)
  if (Panel === DayOwnershipPanel && user) {
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
    expect(api.get).toHaveBeenCalledWith('/v1/attendance/settings/day-policies/catalog')
  } else expect(api.get).not.toHaveBeenCalled()
  expect(screen.queryAllByRole('button', { name: /保存|新增|创建|启用|暂停|停止|核对选用|预览|预估|复制为|读取原/ })).toHaveLength(0)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('收窄公司范围关闭旧维护表单；恢复后不带回旧输入', async () => {
  const view = (company: boolean) => <App><AttendanceAccessProvider user={{ ...writer, data_scope_unrestricted: company }}><ScheduleOverlapPanel employees={[]} sources={[]} /></AttendanceAccessProvider></App>
  const r = render(view(true))
  fireEvent.click(await screen.findByRole('button', { name: '保存重叠检查版本' }))
  fireEvent.change(await screen.findByLabelText('开始日期'), { target: { value: '2026-11-03' } })
  r.rerender(view(false))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.queryByRole('button', { name: '保存重叠检查版本' })).not.toBeInTheDocument()
  r.rerender(view(true))
  fireEvent.click(await screen.findByRole('button', { name: '保存重叠检查版本' }))
  expect(await screen.findByLabelText('开始日期')).toHaveValue('')
  expect(api.post).not.toHaveBeenCalled()
})
it('收窄范围关闭旧启用确认，恢复后必须重新发起', async () => {
  vi.mocked(api.get).mockResolvedValue([{ id: 8, name: '合成旧确认', version: 1, scope_type: 'employee', effective_from: '2026-11-01', effective_to: '2026-11-30', digest: 'a'.repeat(64), consumer_state: 'preview_only', execution_event_id: 0 }])
  const view = (company: boolean) => <App><AttendanceAccessProvider user={{ ...overtimeRuleTestManager, data_scope_unrestricted: company }}><RuleVersionPanel sources={[]} employees={[]} /></AttendanceAccessProvider></App>
  const r = render(view(true))
  fireEvent.click(await screen.findByRole('button', { name: '用于重算' }))
  await screen.findByRole('dialog')
  r.rerender(view(false))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  r.rerender(view(true))
  await screen.findByRole('button', { name: '用于重算' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('角色范围变化后旧请求返回不能复活旧目录', async () => {
  let resolve!: (rows: unknown[]) => void
  vi.mocked(api.get).mockReturnValueOnce(new Promise(r => { resolve = r }) as never)
  const view = (company: boolean) => <App><AttendanceAccessProvider user={{ ...overtimeRuleTestManager, data_scope_unrestricted: company }}><RuleVersionPanel sources={[]} employees={[]} /></AttendanceAccessProvider></App>
  const r = render(view(true))
  await waitFor(() => expect(api.get).toHaveBeenCalled())
  r.rerender(view(false))
  resolve([{ id: 9, name: '不能复活的目录', version: 1 }])
  await waitFor(() => expect(screen.queryByText('不能复活的目录')).not.toBeInTheDocument())
  expect(screen.queryByRole('button', { name: '保存规则存档' })).not.toBeInTheDocument()
})
it('范围未确认显示通俗说明，管理员仍可通过角色配置取得入口', async () => {
  const view = (user: CurrentUser) => <App><AttendanceAccessProvider user={user}><CompanyAttendanceNotice><RuleVersionPanel sources={[]} employees={[]} /></CompanyAttendanceNotice></AttendanceAccessProvider></App>
  const r = render(view({ ...writer, data_scope_unrestricted: false }))
  expect(screen.getByText('只有获授权的考勤管理员可以维护全公司的考勤方案')).toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalled()
  r.rerender(view({ ...writer, roles: ['super_admin'], is_super: true, permissions: [], data_scope_unrestricted: undefined }))
  expect(await screen.findByRole('button', { name: '保存规则存档' })).toBeInTheDocument()
})
