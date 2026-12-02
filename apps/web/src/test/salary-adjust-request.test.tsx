import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { portalApi, type SalaryAdjustmentBasis, type TodoItem } from '../api/portal'
import { ApprovalContent } from '../components/ApprovalContent'
import { SalaryAdjustmentResult } from '../components/SalaryAdjustmentRequest'
import PortalPage from '../pages/PortalPage'

configure({ asyncUtilTimeout: 90000 })
const v = 'd'.repeat(64)
const day = '2027-01-01'
const data = { instance_id: 51, business_type: 'salary_adjust', status: 'approved', form: { effective_date: day, salary_kind: 'annual', new_amount: '130000.50' },
  nodes: [], timeline: [] }
const who: CurrentUser = { user_id: 1, employee_id: 3, username: '合成员工', roles: ['role'], permissions: ['portal:access'] }
const show = (node: React.ReactNode) => render(<ConfigProvider locale={zhCN}><App>{node}</App></ConfigProvider>)
const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
async function open() {
  show(<PortalPage user={who} />); fireEvent.click(await screen.findByRole('button', { name: /发起申请/ }))
  const input = await screen.findByRole('combobox', { name: '类型' }); fireEvent.mouseDown(input.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('调薪', { selector: '.ant-select-item-option-content' })); fill('标题', '调整工资样本')
}
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/attendance/summary') ? { period: '2026-12', summary: {}, days: [] } as never :
    path.includes('/my/requests/page?') ? { total: 0, page: 1, page_size: 50, items: [] } as never :
    path.includes('/capabilities') ? { items: [] } as never : [] as never)
  vi.spyOn(portalApi, 'createRequest').mockResolvedValue({ instance_id: 51, status: 'pending', message: '已提交' })
  vi.spyOn(portalApi, 'resubmitRequest').mockResolvedValue({ instance_id: 51, status: 'pending', message: '已重新提交' })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it.each(['monthly','annual'] as const)('员工按所选日期已生效的%s方案申报调薪，仅发送本人填写的金额', async kind => {
  vi.spyOn(portalApi, 'salaryAdjustmentBasis').mockResolvedValue({ effective_date: day, salary_kind: kind, expected_salary_version: v })
  await open(); fill('调薪生效日期', day)
  const label = kind === 'monthly' ? '调整后月薪（元）' : '调整后年薪（元）'
  await screen.findByLabelText(label); fill(label, '12345.67')
  expect(screen.getByText(/年薪的发放月份和分配比例继续沿用原方案/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith({ request_id: expect.any(String), request_type: 'salary_adjust', title: '调整工资样本',
    detail: { effective_date: day, salary_kind: kind, expected_salary_version: v, new_amount: '12345.67' } }))
})
it('更改日期后只采纳最新工资方案，先前的迟到结果不能恢复月薪', async () => {
  let finish!: (value: SalaryAdjustmentBasis) => void
  vi.spyOn(portalApi, 'salaryAdjustmentBasis').mockImplementation(date => date === day ? new Promise(r => { finish = r }) :
    Promise.resolve({ effective_date: date, salary_kind: 'annual', expected_salary_version: v }))
  await open(); fill('调薪生效日期', day); await waitFor(() => expect(finish).toBeTypeOf('function'))
  fill('调薪生效日期', '2027-06-01'); await screen.findByLabelText('调整后年薪（元）')
  await act(async () => finish({ effective_date: day, salary_kind: 'monthly', expected_salary_version: 'c'.repeat(64) }))
  expect(screen.queryByLabelText('调整后月薪（元）')).not.toBeInTheDocument()
  expect(screen.getByLabelText('调整后年薪（元）')).toHaveValue('')
})
it('无法核对当日工资方案时保留服务端原因并阻止提交', async () => {
  vi.spyOn(portalApi, 'salaryAdjustmentBasis').mockRejectedValue(new Error('当日没有适用的工资方案'))
  await open(); fill('调薪生效日期', day)
  expect(await screen.findByText('当日没有适用的工资方案')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await screen.findByText('请先核对生效日期适用的工资方案。'); expect(portalApi.createRequest).not.toHaveBeenCalled()
})
it('本人从我的申请查看已办理的新年薪与生效日期', async () => {
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50, items: [
    { instance_id: 51, business_type: 'salary_adjust', status: 'approved', submitted_at: null, title: '已批调薪' }] })
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...data, salary_adjust_effect: { salary_kind: 'annual', effective_date: day, new_amount: '130000.50', profile_id: 42 } })
  show(<PortalPage user={who} />); fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看调薪申请' }))
  expect(await screen.findByText('已登记调薪')).toBeInTheDocument(); expect(screen.getByText(/申请调整后的年薪：130000.50 元/)).toBeInTheDocument()
  expect(screen.queryByText('42')).not.toBeInTheDocument()
})
it('驳回重提时重新读取当前方案，不沿用旧金额和旧版本', async () => {
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...data, status: 'rejected', can_resubmit: true })
  vi.spyOn(portalApi, 'salaryAdjustmentBasis').mockResolvedValue({ effective_date: day, salary_kind: 'monthly', expected_salary_version: v })
  show(<SalaryAdjustmentResult id={51} edit close={() => {}} saved={() => {}} />)
  expect(await screen.findByLabelText('调整后月薪（元）')).toHaveValue(''); fill('调整后月薪（元）', '8800')
  fireEvent.click(screen.getByRole('button', { name: '重新提交调薪申请' }))
  await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(51, { effective_date: day, salary_kind: 'monthly', expected_salary_version: v, new_amount: '8800' }))
})
it('审批显示工资类别并遵守服务器返回的金额隐藏状态', () => {
  const item: TodoItem = { node_name: '调薪审批', node_id: 3, instance_id: 51, applicant_id: 2, submitted_at: null, business_type: 'salary_adjust',
    can_act: false, content_hidden: true, form: { salary_kind: 'annual', expected_salary_version: v, new_amount: '***' } }
  show(<ApprovalContent item={item} />); expect(screen.getByText('年薪')).toBeInTheDocument(); expect(screen.getByText('***')).toBeInTheDocument()
  expect(screen.queryByText(v)).not.toBeInTheDocument()
})

it('旧调薪即使从重提链接打开也只显示原详情', async () => {
  const message='原申请资料需要核对，请另发新申请。'
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...data, status:'rejected', can_resubmit:false, resubmit_message:message,
    form:{note:'历史申请填写的说明'} })
  show(<SalaryAdjustmentResult id={51} edit close={vi.fn()} saved={vi.fn()} />)
  const notice = await screen.findByText(message)
  await waitFor(() => expect(notice).toBeVisible())
  expect(screen.getByText(/历史申请填写的说明/)).toBeVisible()
  expect(screen.queryByRole('button', {name:'重新提交调薪申请'})).not.toBeInTheDocument()
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})
