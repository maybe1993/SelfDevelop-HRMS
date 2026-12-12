import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import { PayrollAdjustmentDialog } from '../components/PayrollAdjustmentDialog'
import { RoleAccessProvider } from '../components/RoleAccess'

const user: CurrentUser = {user_id: 5, username: '测试薪资专员', employee_id: 16, roles:['custom'],
  permissions: ['payroll:read', 'payroll:adjust'], field_visibility: {'payroll:view_amount': {payroll:'visible'}}}
const record = { id: 24, period: '2026-11', status:'locked', final_net_pay:'100.00',
  adjustments:[{id:9, amount:'3.00', reason:'原补发记录'}] }
function open(current: CurrentUser = user) {
  const saved = vi.fn()
  render(<RoleAccessProvider user={current} read="payroll:read" permission="payroll:adjust">
    <PayrollAdjustmentDialog detailId={24} employeeNo="001" name="测试员工" period="2026-11" close={vi.fn()} saved={saved} />
  </RoleAccessProvider>)
  return saved
}
afterEach(() => {cleanup(); vi.restoreAllMocks()})
it('核对已有记录后按原工资期补发，携带已读的最后一笔调整', async () => {
  vi.spyOn(api,'get').mockResolvedValue(record)
  const post = vi.spyOn(api,'post').mockResolvedValue({id:10,detail_id:24,adjust_type:'supplement',amount:'15.0000'})
  const saved = open()
  await screen.findByText('原补发记录')
  const button = screen.getByRole('button',{name:'确认登记'})
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText('调整金额'), {target:{value:'15'}})
  fireEvent.change(screen.getByLabelText('调整原因和依据'), {target:{value:'11月生产3件，每件5元'}})
  fireEvent.click(button)
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1))
  expect(post).toHaveBeenCalledWith('/v1/payroll/details/24/adjustments',
    {adjust_type:'supplement',amount:'15',reason:'11月生产3件，每件5元',expected_last_adjustment_id:9})
})
it('只读和金额隐藏角色没有调整表单', () => {
  const get=vi.spyOn(api,'get')
  open({...user,permissions:['payroll:read']})
  expect(screen.queryByRole('dialog')).toBeNull()
  cleanup()
  open({...user,field_visibility:{}})
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(get).not.toHaveBeenCalled()
})

it.each([
  ['缺明细', {id: 10}],
  ['重复', {id: 9, detail_id: 24, adjust_type: 'supplement', amount: '15'}],
  ['其他人的工资', {id: 10, detail_id: 25, adjust_type: 'supplement', amount: '15'}],
  ['方向不符', {id: 10, detail_id: 24, adjust_type: 'reversal', amount: '15'}],
  ['金额不符', {id: 10, detail_id: 24, adjust_type: 'supplement', amount: '15.0001'}],
  ['空结果', undefined],
] as const)('保存结果%s时只重新读取，不自动再登记', async (_, result) => {
  const get = vi.spyOn(api,'get').mockResolvedValueOnce(record).mockResolvedValue({
    ...record, status:'adjusted', final_net_pay:'115.00',
    adjustments:[...record.adjustments,{id:10,amount:'15.00',reason:'已补登记的计件收入'}],
  })
  const post = vi.spyOn(api,'post').mockResolvedValue(result)
  const saved = open()
  await screen.findByText('原补发记录')
  fireEvent.change(screen.getByLabelText('调整金额'), {target:{value:'15'}})
  fireEvent.change(screen.getByLabelText('调整原因和依据'), {target:{value:'已补登记的计件收入'}})
  fireEvent.click(screen.getByRole('button',{name:'确认登记'}))
  expect(await screen.findByText(/暂时无法确认这笔调整是否已登记/)).toBeInTheDocument()
  expect(screen.getByRole('button',{name:'确认登记'})).toBeDisabled()
  fireEvent.click(screen.getByRole('button',{name:'查看最新调整记录'}))
  await screen.findByText('已补登记的计件收入')
  expect(screen.getByLabelText('调整金额')).toHaveValue('')
  expect(screen.getByRole('button',{name:'确认登记'})).toBeDisabled()
  expect(saved).not.toHaveBeenCalled()
  expect(post).toHaveBeenCalledTimes(1)
  expect(get).toHaveBeenCalledTimes(2)
})
