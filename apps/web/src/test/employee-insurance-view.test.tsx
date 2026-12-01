import { App } from 'antd'
import { cleanup, configure, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi } from '../api/portal'
import { MyInsurancePanel } from '../components/MyInsurancePanel'
import PortalPage from '../pages/PortalPage'

configure({ asyncUtilTimeout: 90000 })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it.each([['portal:access'], ['portal:access','insurance:read']])('从员工中心只读本人参保，普通员工或兼任人事均适用 %s', async (...permissions) => {
  const result = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/my/insurance-coverage?effective_month=')) return { effective_month: path.split('effective_month=')[1], coverage: { si: {status:'active',policy_name:'本人的合成参保政策',declared_base:'6500.00',base_used:'6000.00'}, hf:{status:'stopped'} }, si_employee:'590.00',hf_employee:'0.00' } as never
    if (path.includes('/attendance/summary')) return { summary: {}, days: [] } as never
    if (path.includes('/my/requests/page?')) return { page: 1, page_size: 50, total: 2, items: [
      {instance_id:81,business_type:'si_change',status:'rejected',title:'以前退回的参保申请'},
      {instance_id:80,business_type:'si_change',status:'pending',title:'以前待办的参保申请'},
    ] } as never
    if (path === '/v1/my/todo') return [{node_id:50,instance_id:80,business_type:'si_change',node_name:'核对',can_act:false,form:{title:'旧参保单'},review_message:'旧参保申请只供查看。如需变更，请联系人事。'}] as never
    if (path.includes('/capabilities')) return { items: [] } as never
    return [] as never
  })
  const post = vi.spyOn(api, 'post')
  render(<App><PortalPage user={{ user_id: 31, employee_id: 9, username: '参保样本', roles: ['configured'], permissions }} /></App>)
  expect(await screen.findByText('旧参保申请仅供查阅')).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('tab', {name:'更多'}))
  expect(await screen.findByText('本人的合成参保政策')).toBeInTheDocument()
  expect(screen.getByText('6500.00')).toBeInTheDocument(); expect(screen.getByText('6000.00')).toBeInTheDocument()
  expect(result.mock.calls.some(([path]) => path.includes('/v1/my/insurance-coverage?effective_month='))).toBe(true)
  expect(post.mock.calls.some(([path]) => path.includes('/insurance/preview'))).toBe(false)
  fireEvent.click(screen.getByRole('button',{name:'查看本人工资条'}))
  expect(await screen.findByRole('tab',{name:'工资条',selected:true})).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab',{name:'我的申请'}))
  expect(await screen.findByText('以前退回的参保申请')).toBeInTheDocument()
  expect(screen.getByText('以前待办的参保申请')).toBeInTheDocument()
  expect(screen.queryByRole('button',{name:/重新提交|催办|撤回/})).not.toBeInTheDocument()
})
it('分开显示五险和公积金，没有参保资料不猜零，授权范围外不显示基数', async () => {
  const fetch = vi.spyOn(portalApi,'insurance').mockResolvedValueOnce({effective_month:'2026-11',coverage:{si:{status:'missing'},hf:{status:'stopped'}},si_employee:null,hf_employee:'0.00'})
    .mockRejectedValueOnce(new Error('读取失败')).mockResolvedValueOnce({effective_month:'2026-12',coverage:{si:{status:'active'},hf:{status:'active'}},si_employee:'321.00',hf_employee:'123.00'})
  const payslips = vi.fn()
  const view = render(<MyInsurancePanel key="11" period="2026-11" openPayslips={payslips} />)
  expect(await screen.findByText('已停缴')).toBeInTheDocument()
  expect(screen.getByText('0.00')).toBeInTheDocument(); expect(screen.getAllByText('待核对')).toHaveLength(2)
  expect(screen.queryByText('申报基数（元）')).not.toBeInTheDocument()
  view.rerender(<MyInsurancePanel key="12" period="2026-12" openPayslips={payslips} />)
  expect(await screen.findByText('读取失败')).toBeInTheDocument(); expect(screen.queryByText('0.00')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', {name:'重新读取'}))
  expect(await screen.findByText('321.00')).toBeInTheDocument()
  expect(fetch).toHaveBeenLastCalledWith('2026-12')
  fireEvent.click(screen.getByRole('button',{name:'查看本人工资条'})); expect(payslips).toHaveBeenCalledOnce()
})
it('员工直接在我的社保切换月份，停缴和待核对分别显示，清空月份时收起旧记录', async () => {
  const fetch = vi.spyOn(portalApi, 'insurance').mockResolvedValueOnce({
    effective_month: '2027-02', coverage: { si: { status: 'active' }, hf: { status: 'active' } },
    si_employee: '250.00', hf_employee: '70.00',
  }).mockResolvedValueOnce({
    effective_month: '2027-01', coverage: { si: { status: 'active', review_message: '五险的缴费比例没有填齐。' }, hf: { status: 'stopped' } },
    si_employee: null, hf_employee: '0.00',
  })
  render(<MyInsurancePanel period="2027-02" openPayslips={() => {}} />)
  expect(await screen.findByText('250.00')).toBeInTheDocument()
  const month = screen.getByLabelText('参保月份')
  fireEvent.change(month, { target: { value: '2027-01' } })
  expect(await screen.findByText(/五险的缴费比例没有填齐/)).toBeInTheDocument()
  expect(screen.getByText('已停缴')).toBeInTheDocument()
  expect(screen.queryByText('250.00')).not.toBeInTheDocument()
  fireEvent.change(month, { target: { value: '' } })
  expect(screen.getByText('请选择要查看的参保月份。')).toBeInTheDocument()
  expect(screen.queryByText('0.00')).not.toBeInTheDocument()
  expect(fetch.mock.calls).toEqual([['2027-02'], ['2027-01']])
})
