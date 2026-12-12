import { overtimeRuleTestManager } from './attendanceTestRender'
import { render } from '@testing-library/react'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { App } from 'antd'
import { RuleVersionPanel } from '../components/RuleVersionPanel'
import { api, ApiError } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => { vi.clearAllMocks() })
function open(sources: { id: number; name: string; status: string; can_manage?: boolean }[] = []) { render(<App><AttendanceAccessProvider user={overtimeRuleTestManager}><RuleVersionPanel sources={sources} employees={[{ id: 7, name: '隔离员工' }]} /></AttendanceAccessProvider></App>) }
it('没有管理权限或读取失败时不开放保存、核对入口', async () => {
  vi.mocked(api.get).mockRejectedValue(new ApiError(403, { code: 'FORBIDDEN', message: '需要全公司考勤管理范围' }))
  open()
  expect(await screen.findByText('需要全公司考勤管理范围')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存规则存档' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('下一次核对失败时清除上次命中，不能保留成功假象', async () => {
  vi.mocked(api.get).mockResolvedValue([])
  vi.mocked(api.post).mockResolvedValueOnce({ selected: { id: 1, name: '人员规则', version: 1, effective_from: '2026-11-01', effective_to: '2026-12-31' }, message: '尚未实际计算', basis: '仅核对', reason: '命中' }).mockRejectedValueOnce(new Error('规则引用损坏'))
  open()
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '核对员工' }))
  fireEvent.click(await screen.findByText('隔离员工'))
  fireEvent.click(screen.getByRole('button', { name: '核对选用依据' }))
  expect(await screen.findByText(/人员规则，版本1/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '核对选用依据' }))
  await waitFor(() => expect(screen.queryByText(/人员规则，版本1/)).not.toBeInTheDocument())
  expect(await screen.findByText('规则引用损坏')).toBeInTheDocument()
}, 15000)
it('规则存档只有明确确认后才会用于重算', async () => {
  const row = { id: 8, name: '首批分钟规则', version: 1, scope_type: 'employee', effective_from: '2026-11-01', effective_to: '2026-11-30', digest: 'a'.repeat(64), consumer_state: 'preview_only', execution_event_id: 0 }
  vi.mocked(api.get).mockResolvedValue([row])
  vi.mocked(api.post).mockResolvedValue({ ...row, consumer_state: 'enabled', execution_event_id: 1 })
  open()
  fireEvent.click(await screen.findByRole('button', { name: '用于重算' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/四种计时方式均可按页面所列条件使用/)).toHaveTextContent('2026-11-01 至 2026-11-30')
  expect(within(dialog).getByText(/含起止当天/)).toHaveTextContent('请重算相关日报')
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(await screen.findByRole('button', { name: '确认用于重算' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/rule-versions/8/execution/enabled', { expected_digest: 'a'.repeat(64), expected_event_id: 0 }))
}, 20000)

it('存档只选服务器确认可管理的原规则，并正常保存', async () => {
  const digest = 'b'.repeat(64)
  vi.mocked(api.get).mockImplementation(async path => path.endsWith('/sources/1') ? { digest } as never : [] as never)
  vi.mocked(api.post).mockResolvedValue({ id: 10 })
  open([
    { id: 1, name: '可存档规则', status: 'active', can_manage: true },
    { id: 2, name: '不可管理规则', status: 'active', can_manage: false },
    { id: 3, name: '权限待确认规则', status: 'active' },
  ])
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '原规则' }))
  expect(screen.queryByText('不可管理规则')).not.toBeInTheDocument()
  expect(screen.queryByText('权限待确认规则')).not.toBeInTheDocument()
  fireEvent.click(await screen.findByText('可存档规则', { selector: '.ant-select-item-option-content' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '保存规则存档' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: '保存规则存档' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/attendance/rule-versions', expect.objectContaining({ source_id: 1, expected_digest: digest, effective_from: expect.any(String), effective_to: expect.any(String) })))
}, 20000)

it('计时说明区分四种方式、跨夜、上限和补偿条件', async () => {
  vi.mocked(api.get).mockResolvedValue([])
  open()
  expect(await screen.findByText(/仅按打卡须关闭审批/)).toHaveTextContent('仅按审批、按重合时段和取较短均须开启审批')
  expect(screen.getByText(/取较短时分别合计审批和打卡时长/)).toHaveTextContent('两段可以不重合')
  expect(screen.getByText(/按重合时段只计批准时段/)).toHaveTextContent('与有效打卡重合的部分')
  expect(screen.getByText(/跨夜请使用需审批的计时方式/)).toHaveTextContent('核对相邻日期的排班和打卡')
  expect(screen.getByText(/开始日期不能早于原规则的计划生效日/)).toBeInTheDocument()
  expect(screen.getByText(/有单日上限时先按上限截取/)).toHaveTextContent('再检查是否达到起算时长')
  expect(screen.getByText(/周、月上限用于须审批的规则/)).toHaveTextContent('提交和最终批准时都检查')
  expect(screen.getByText(/分别至少为 1.5、2 和 3 倍/)).toHaveTextContent('休息日可在加班费和调休中选一种')
  expect(api.post).not.toHaveBeenCalled()
})
