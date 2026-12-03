import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { BankAccountEditor, BankExportButton } from '../components/PayrollBank'
import { RoleAccessProvider } from '../components/RoleAccess'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })
function page(codes: string[], fields: CurrentUser['field_visibility']) {
  const user = { user_id: 9, username: '演示', employee_id: 7, permissions: ['payroll:read', ...codes], roles: [], field_visibility: fields }
  return render(<RoleAccessProvider read="payroll:read" permission="salary:write" user={user}>
    <BankAccountEditor employee={7} /><BankExportButton task={{ id: 12, period: '2026-11' }} />
  </RoleAccessProvider>)
}
const bank = { 'employee:view_bank': { payroll: 'visible' as const } }
const full = { ...bank, 'payroll:view_amount': { payroll: 'visible' as const } }

it('只读或只可看审批账号时隐藏两个入口', () => {
  const get = vi.spyOn(api, 'get')
  const v = page([], full)
  expect(screen.queryByText('工资收款资料')).not.toBeInTheDocument()
  expect(screen.queryByText('银行代发')).not.toBeInTheDocument()
  v.unmount()
  page(['payroll:bank_export','payroll:bank_account_manage'], { 'employee:view_bank': { approval: 'visible' } })
  expect(screen.queryByText('工资收款资料')).not.toBeInTheDocument()
  expect(screen.queryByText('银行代发')).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalled()
})

it('维护账号时可核对尾号，更换时提交已读版本', async () => {
  vi.spyOn(api,'get').mockResolvedValue({ account: { version_id: 3, holder: '演示户', last_four: '1234' } })
  const put = vi.spyOn(api,'put').mockResolvedValue({})
  page(['payroll:bank_account_manage'],bank)
  expect(screen.queryByText('银行代发')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'工资收款资料'}))
  await screen.findByText(/尾号为 1234/)
  fireEvent.change(screen.getByLabelText('收款账号'), { target: {value:'0000000005678'} })
  fireEvent.click(screen.getByRole('button',{name:'保存收款资料'}))
  await waitFor(() => expect(put).toHaveBeenCalledWith('/v1/payroll/bank-accounts/7', { holder:'演示户', account:'0000000005678', expected_version_id:3 }))
})

it('成功导出后刷新记录，记录页不包含完整账号', async () => {
  vi.spyOn(api,'get').mockResolvedValueOnce({items:[], next_before:null}).mockResolvedValue({
    items:[{id:1,created_at:'2026-11-10T12:00:00Z',operator_name:'测试薪资专员',people:2,total_amount:'800.60'}],next_before:null})
  const download = vi.spyOn(api,'postDownload').mockResolvedValue({blob:new Blob(['sample']),contentType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',disposition:'attachment; filename="bank-payroll-2026-11-1.xlsx"'})
  const OriginalURL = URL
  vi.stubGlobal('URL', class extends OriginalURL { static createObjectURL() { return 'blob:sample' } static revokeObjectURL() {} })
  vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(() => {})
  page(['payroll:bank_export'],full)
  fireEvent.click(screen.getByRole('button',{name:'银行代发'}))
  const button = await screen.findByRole('button',{name:'导出代发 Excel'})
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(button)
  await screen.findByText('测试薪资专员')
  expect(download).toHaveBeenCalledWith('/v1/payroll/tasks/12/bank-exports')
  expect(screen.getByText('800.60')).toBeInTheDocument()
})
