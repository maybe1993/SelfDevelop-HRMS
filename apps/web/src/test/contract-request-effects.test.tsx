import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { portalApi, type MyContract } from '../api/portal'
import { ApprovalContent } from '../components/ApprovalContent'
import { ContractRequestResult } from '../components/ContractRequestResult'
import PortalPage from '../pages/PortalPage'

configure({ asyncUtilTimeout: 90000 })
const version = 'a'.repeat(64)
const contract: MyContract = { id: 31, contract_version: version, contract_no: '合成合同甲', contract_type: 'fixed_term',
  start_date: '2025-01-01', end_date: '2026-12-31', days_left: 30, terminated: false }
const detail = { instance_id: 12, business_type: 'contract', status: 'approved', form: {
  contract_action: 'amend', source_contract_no: '合成合同甲', end_date: '2027-12-31', note: '协商调整',
}, nodes: [], timeline: [] }
const who: CurrentUser = { user_id: 1, employee_id: 3, username: '合成员工', roles: ['role'], permissions: ['portal:access'] }
const show = (child: React.ReactNode) => render(<ConfigProvider locale={zhCN}><App>{child}</App></ConfigProvider>)
async function select(label: string, text: string) {
  const combo = await screen.findByRole('combobox', { name: label })
  fireEvent.mouseDown(combo.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(text, { selector: '.ant-select-item-option-content' }))
}
const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
async function openApply(action: string) {
  show(<PortalPage user={who} />)
  fireEvent.click(await screen.findByRole('button', { name: /发起申请/ }))
  await select('类型', '合同'); fill('标题', '合成办理'); await select('办理事项', action)
}
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/attendance/summary') ? {
    period: '2026-12', summary: {}, days: [],
  } as never : path.includes('/my/requests/page?') ? { total: 0, page: 1, page_size: 50, items: [] } as never
    : path.includes('/capabilities') ? { items: [] } as never : [] as never)
  vi.spyOn(portalApi, 'contracts').mockResolvedValue([contract, { ...contract, id: 9, contract_no: '已经解除的样本', terminated: true }])
  vi.spyOn(portalApi, 'createRequest').mockResolvedValue({ instance_id: 12, status: 'pending', message: '已提交审批' })
  vi.spyOn(portalApi, 'resubmitRequest').mockResolvedValue({ instance_id: 12, status: 'pending', message: '已重提' })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

it.each(['签订','续签','变更','解除'])('员工在申请入口填写并提交合同%s', async action => {
  await openApply(action)
  if (action !== '签订') {
    await select('原合同', '合成合同甲')
    expect(screen.getByText('当前合同内容')).toBeInTheDocument()
  }
  if (action === '签订') fill('合同编号', '合成新合同')
  if (action === '签订' || action === '续签') {
    await select('合同期限类型', '固定期限')
    fill('开始日期', '2027-01-01'); fill('结束日期', '2027-12-31')
  }
  if (action === '变更') fill('合同备注', '更新工作地点')
  if (action === '解除') fill('合同备注', '双方同意解除')
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  const original = { contract_id: 31, expected_contract_version: version }
  const dates = { start_date: '2027-01-01', end_date: '2027-12-31' }
  const expected = action === '签订' ? { contract_action: 'sign', contract_type: 'fixed_term', contract_no: '合成新合同', ...dates }
    : action === '续签' ? { contract_action: 'renew', ...original, ...dates }
    : action === '变更' ? { contract_action: 'amend', ...original, remark: '更新工作地点' }
    : { contract_action: 'terminate', ...original, remark: '双方同意解除' }
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith({
    request_id: expect.any(String), title: '合成办理', request_type: 'contract', detail: expected,
  }))
})

it('已变更的合同能从本人申请回看当时的前后条款', async () => {
  vi.spyOn(portalApi, 'myRequestsPage').mockResolvedValue({ total: 1, page: 1, page_size: 50, items: [{
    instance_id: 12, status: 'approved', business_type: 'contract', title: '合成变更', submitted_at: null,
  }] })
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...detail, contract_effect: { operation: 'amend',
    source_contract_no: '合成合同甲', result_contract_no: '合成合同甲', before_terms: { end_date: '2026-12-31' }, after_terms: { end_date: '2027-12-31' } } })
  show(<PortalPage user={who} />)
  fireEvent.click(await screen.findByRole('tab', { name: '我的申请' }))
  fireEvent.click(await screen.findByRole('button', { name: '查看合同申请' }))
  const modal = await screen.findByRole('dialog', { name: '合同申请详情' })
  expect(await within(modal).findByText('已办理合同变更')).toBeInTheDocument()
  expect(within(modal).getByText('2026-12-31')).toBeInTheDocument()
  expect(within(modal).getAllByText('2027-12-31')).toHaveLength(2)
})

it('原合同已变且申请被驳回后必须重新选择当前合同并核对条款', async () => {
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...detail, status: 'rejected', can_resubmit: true, form: { ...detail.form, expected_contract_version: 'b'.repeat(64) },
    timeline: [{ action: 'reject', actor_id: 4, at: null, comment: '合同条款已变，请核对后重提' }] })
  show(<ContractRequestResult id={12} edit close={() => {}} saved={() => {}} />)
  fireEvent.click(await screen.findByRole('button', { name: '重新提交合同申请' }))
  expect(screen.getByText('驳回说明：合同条款已变，请核对后重提')).toBeInTheDocument()
  expect(await screen.findByText('请选择本人合同')).toBeInTheDocument(); expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
  await select('原合同', '合成合同甲'); fill('合同备注', '已核对现行条款')
  fireEvent.click(screen.getByRole('button', { name: '重新提交合同申请' }))
  await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(12, {
    contract_action: 'amend', contract_id: 31, expected_contract_version: version, remark: '已核对现行条款', note: '协商调整',
  }))
})

it('旧批准单缺少办理记录时保留真实状态', async () => {
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...detail, form: {}, contract_effect: null })
  show(<ContractRequestResult id={12} edit={false} close={() => {}} saved={() => {}} />)
  expect(await screen.findByText('这份旧申请没有记录具体办理事项。')).toBeInTheDocument()
  expect(screen.getByText('这份申请没有合同办理记录。')).toBeInTheDocument()
})

it('合同审批只展示可读的合同内容，保留原合同编号', () => {
  show(<ApprovalContent item={{ node_id: 4, instance_id: 12, node_name: '合同审批', applicant_id: 3, submitted_at: null, business_type: 'contract', form: { source_contract_no: '合成合同甲', contract_id: 31,
    expected_contract_version: version, contract_action: 'amend', contract_category: 'intern', remark: '更改条款' } }} />)
  expect(screen.getByText('变更')).toBeInTheDocument()
  expect(screen.getByText('实习协议')).toBeInTheDocument()
  expect(screen.getByText('合成合同甲')).toBeInTheDocument()
  expect(screen.queryByText(version)).not.toBeInTheDocument()
})

it('已解除合同能更正备注，页面不再提供修改起止日期', async () => {
  await openApply('变更')
  await select('原合同', '已经解除的样本（已解除）')
  expect(screen.queryByLabelText('开始日期')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('结束日期')).not.toBeInTheDocument()
  fill('合同备注', '更正当时备注')
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledWith(expect.objectContaining({ detail: {
    contract_action: 'amend', contract_id: 9, expected_contract_version: version, remark: '更正当时备注',
  } })))
})

it('旧合同即使从重提链接打开也只显示原详情', async () => {
  const message='原申请资料需要核对，请另发新申请。'
  vi.spyOn(portalApi, 'requestDetail').mockResolvedValue({ ...detail, status:'rejected', can_resubmit:false, resubmit_message:message,
    form:{note:'历史申请填写的说明'} })
  show(<ContractRequestResult id={12} edit close={vi.fn()} saved={vi.fn()} />)
  const notice = await screen.findByText(message)
  await waitFor(() => expect(notice).toBeVisible())
  expect(screen.getByText(/历史申请填写的说明/)).toBeVisible()
  expect(screen.queryByRole('button', {name:'重新提交合同申请'})).not.toBeInTheDocument()
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})
