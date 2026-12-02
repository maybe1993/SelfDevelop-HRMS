import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { hrApi, type ContractRowItem } from '../api/hr'
import ContractManagePage from '../pages/ContractManagePage'

configure({ asyncUtilTimeout: 90000 })
const who: CurrentUser = { user_id: 7, employee_id: 8, roles: ['configured'], username: '人事查阅账号', permissions: ['employee:read'] }
const privateNote = '仅供指定经办核对的合成备注'
const contract: ContractRowItem = { id: 31, employee_id: 3, employee_name: '合成员工', employee_no: 'SYNTHETIC',
  contract_no: '合成合同乙', contract_type: 'fixed_term', contract_category: 'intern', contract_category_label: '实习协议',
  signed_date: null, start_date: '2023-01-01', end_date: '2027-12-31', days_left: 395, status: 'active',
  probation_months: null, renewal_count: 0, terminated: false, terminated_date: null, remark: privateNote }
const note = { operation: 'amend', source: 'approval' as const, created_at: '2026-12-01T01:00:00Z',
  before_terms: { end_date: '2026-12-31' }, after_terms: { end_date: '2027-12-31' } }
beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue([] as never)
  vi.spyOn(hrApi, 'listContracts').mockResolvedValue({ total: 1, items: [contract] })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function open(user = who) {
  render(<ConfigProvider locale={zhCN}><App><ContractManagePage user={user} /></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button', { name: /详\s*情/ }))
}
it('只读HR从合同详情查看两页历史，分清审批与HR办理，并能回查变更前后', async () => {
  const history = vi.spyOn(hrApi, 'contractHistory').mockImplementation(async (_, page) => ({
    total: 21, page, page_size: 20, items: page === 1 ? Array.from({ length: 20 }, () => note) :
      [{ ...note, operation: 'sign', source: 'manual', before_terms: null, after_terms: { contract_no: '原始合同' } }],
  }))
  await open()
  expect(await screen.findAllByText('办理前合同')).toHaveLength(20)
  expect(screen.getAllByText('2026-12-31')).toHaveLength(20)
  expect(screen.getAllByText(/审批通过后办理/)).toHaveLength(20)
  expect(screen.queryByRole('button', { name: /续签/ })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '下一页记录' }))
  expect(await screen.findByText('原始合同')).toBeInTheDocument()
  expect(screen.getByText(/HR 直接办理/)).toBeInTheDocument()
  expect(history).toHaveBeenCalledWith(31, 2)
  expect(screen.getByRole('button', { name: '下一页记录' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '上一页记录' }))
  expect(await screen.findAllByText('办理前合同')).toHaveLength(20)
})
it('查询失败可重试，仅在成功查到空历史时说明暂无记录', async () => {
  vi.spyOn(hrApi, 'contractHistory').mockRejectedValueOnce(new Error('暂时无法查询')).mockResolvedValue({ total: 0, page: 1, page_size: 20, items: [] })
  await open()
  expect(await screen.findByText('暂时无法查询')).toBeInTheDocument()
  expect(screen.queryByText('这份合同暂无办理记录。')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }))
  expect(await screen.findByText('这份合同暂无办理记录。')).toBeInTheDocument()
})

it.each([true, false])('合同当前及历史备注按HR角色显示 %s', async (visible) => {
  vi.spyOn(hrApi, 'contractHistory').mockResolvedValue({ total: 1, page: 1, page_size: 20, items: [
    { ...note, before_terms: { remark: privateNote }, after_terms: { remark: privateNote } },
  ] })
  await open({ ...who, field_visibility: { 'employee:view_other_sensitive': { personnel: visible ? 'visible' : 'hidden' } } })
  await waitFor(() => expect(screen.getAllByText(visible ? privateNote : '已隐藏')).toHaveLength(3))
  if (!visible) expect(screen.queryByText(privateNote)).not.toBeInTheDocument()
})

it('翻到下一页会读取下一份合同，筛选已到期时从第一页开始', async () => {
  vi.mocked(hrApi.listContracts).mockImplementation(async query => {
    const params = new URLSearchParams(query)
    if (params.get('status') === 'expired') {
      return { total: 1, items: [{ ...contract, contract_no: '筛选后的合同', status: 'expired', days_left: -1 }] }
    }
    const second = params.get('page') === '2'
    return { total: 101, items: [{ ...contract, contract_no: second ? '第二页合同' : '第一页合同' }] }
  })
  render(<ConfigProvider locale={zhCN}><App><ContractManagePage user={who} /></App></ConfigProvider>)
  await screen.findByText('第一页合同')
  fireEvent.click(screen.getByTitle('2'))
  await screen.findByText('第二页合同')
  expect(screen.queryByText('第一页合同')).not.toBeInTheDocument()
  fireEvent.mouseDown(screen.getAllByRole('combobox')[0])
  fireEvent.click(await screen.findByText('已到期', { selector: '.ant-select-item-option-content' }))
  await screen.findByText('筛选后的合同')
  const params = new URLSearchParams(vi.mocked(hrApi.listContracts).mock.lastCall?.[0])
  expect([params.get('page'), params.get('status')]).toEqual(['1', 'expired'])
  expect(screen.getByText('已到期', { selector: '.ant-tag' })).toBeInTheDocument()
})

it.each([false, true])('身份证件只能部分显示时，HR看到缺少的权限，不能读取原件名称，超级管理员 %s', async isSuper => {
  vi.spyOn(hrApi, 'contractHistory').mockResolvedValue({ total: 0, page: 1, page_size: 20, items: [] })
  await open({ ...who, is_super: isSuper, permissions: ['employee:read', 'employee:contract_attachment_read'],
    field_visibility: { 'employee:view_identity': { personnel: 'masked' }, 'employee:view_contact': { personnel: 'visible' },
      'employee:view_dates': { personnel: 'visible' }, 'payroll:view_amount': { payroll: 'visible' } } })
  expect(await screen.findByText(/你还缺少以下内容的完整查看权限：身份证件/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '查看合同原件' })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/attachments'))).toBe(false)
})

it('人事管理员在对应合同详情上传并回看签署原件', async () => {
  vi.spyOn(hrApi, 'contractHistory').mockResolvedValue({ total: 0, page: 1, page_size: 20, items: [] })
  const file = new File(['abc'], '合成签署件.pdf', { type: 'application/pdf' })
  const saved = { id: 'demo-file', filename: file.name, size_bytes: 3 }
  let uploaded = false
  const save = vi.spyOn(api, 'upload').mockImplementation(async () => { uploaded = true; return saved })
  vi.mocked(api.get).mockImplementation(async url => url.endsWith('/attachments') ? { items: uploaded ? [saved] : [] } : [])
  await open({ ...who, permissions: ['employee:read', 'employee:write', 'employee:contract_attachment_read', 'employee:contract_attachment_upload'],
    field_visibility: { 'employee:view_identity': { personnel: 'visible' }, 'employee:view_contact': { personnel: 'visible' },
      'employee:view_dates': { personnel: 'visible' }, 'payroll:view_amount': { payroll: 'visible' } } })
  fireEvent.click(await screen.findByRole('button', { name: '查看合同原件' }))
  await screen.findByText('这份合同还没有已上传的原件')
  fireEvent.change(screen.getByLabelText(/上传已签署的合同原件/), { target: { files: [file] } })
  await screen.findByText(file.name)
  expect(save).toHaveBeenCalledWith('/v1/hr/contracts/31/attachments', expect.any(FormData))
})
