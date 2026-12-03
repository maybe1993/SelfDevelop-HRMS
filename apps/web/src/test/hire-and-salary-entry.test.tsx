import { App } from 'antd'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import type { EmployeeDetail, RosterItem } from '../api/hr'
import HrRosterPage from '../pages/HrRosterPage'

configure({ asyncUtilTimeout: 60000 })
const hr: CurrentUser = { user_id:7, username:'合成人事经办', employee_id:11, roles:['configured'],
  permissions:['employee:read','employee:write'], field_visibility:{
    'employee:view_dates':{personnel:'visible'}, 'employee:view_contact':{personnel:'visible'},
  } }
const writer: CurrentUser = { ...hr, permissions:[...hr.permissions,'payroll:read','salary:write'],
  field_visibility:{...hr.field_visibility,'payroll:view_amount':{payroll:'visible'}} }
const row: RosterItem = { id:11, employee_no:'0007', name:'演示员工', department_id:4, department_name:'演示部门',
  position_id:7, position_name:'演示岗位', status:'active', status_label:'在职', hire_date:'2026-01-01', leave_date:null,
  tenure:{days:9,years:0,months:0,text:'9天'}, contract:null, phone:null, email:null, gender:null,
  id_card_masked:null, emergency_contact:null, emergency_phone:null }
const detail: EmployeeDetail = { ...row, profile:{ gender:null, birth_date:null, phone:null, email:null, address:null,
  emergency_contact:null, emergency_phone:null, id_card_masked:null, previous_employer:null, remark:null }, contracts:[], lifecycle:[] }
const history = { employee_id:11, configuration_token:'a'.repeat(64), items:[], total:0 }
const page = (user: CurrentUser) => <App><HrRosterPage user={user} /></App>

beforeEach(() => {
  vi.spyOn(api,'get').mockImplementation(async path => {
    if (path.startsWith('/v1/hr/roster?')) return {total:1,items:[row]} as never
    if (path === '/v1/hr/employees/11') return detail as never
    if (path.includes('/salary-profiles?')) return history as never
    if (path === '/v1/departments') return [{id:4,name:'演示部门'}] as never
    if (path === '/v1/hr/positions') return [{id:7,name:'演示岗位'}] as never
    return [] as never
  })
  vi.spyOn(api,'post').mockImplementation(async (_path, payload) => {
    const values = payload as { employee_no?: string }
    return { id:12, employee_no:values.employee_no ?? 'E0418', status:'probation' } as never
  })
  vi.spyOn(api, 'put').mockResolvedValue({ message:'已保存' } as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

it.each([undefined,'000018'])('从建档表单自动生成或保存手填工号 %s', async manual => {
  render(page(hr))
  await screen.findByText('演示员工')
  let clicks = 0
  function click(element: HTMLElement) { clicks++; fireEvent.click(element) }
  click(screen.getByRole('button',{name:/办理入职$/}))
  const dialog = within(await screen.findByRole('dialog'))
  const number = dialog.getByLabelText('工号')
  expect(number).toHaveValue('')
  if (manual) { click(number); fireEvent.change(number,{target:{value:manual}}) }
  const name = dialog.getByLabelText('姓名')
  click(name); fireEvent.change(name,{target:{value:'合成新员工'}})
  const phone = dialog.getByLabelText('手机号')
  click(phone); fireEvent.change(phone,{target:{value:'13900000100'}})
  expect((dialog.getByLabelText('入职日期') as HTMLInputElement).value).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  for (const [label, option] of [['部门','演示部门'], ['岗位','演示岗位']]) {
    const dropdown = dialog.getByRole('combobox',{name:label})
    clicks++; fireEvent.mouseDown(dropdown.closest('.ant-select')!.querySelector('.ant-select-selector')!)
    click(await screen.findByText(option,{selector:'.ant-select-item-option-content'}))
  }
  click(dialog.getByRole('button',{name:'确认入职'}))
  await screen.findByText('员工已入职，工号 ' + (manual ?? 'E0418') + '，状态为试用期')
  const [[path, body]] = vi.mocked(api.post).mock.calls
  expect(path).toBe('/v1/hr/employees')
  expect(body).toMatchObject({name:'合成新员工',department_id:4,position_id:7,phone:'13900000100',hire_date:expect.any(String)})
  if (manual) expect(body).toHaveProperty('employee_no',manual)
  else { expect(body).not.toHaveProperty('employee_no'); expect(clicks).toBeLessThanOrEqual(8) }
})

it('从员工列表两次点击进入对应员工的薪资表单，并沿用保存凭据', async () => {
  render(page(writer))
  await screen.findByText('演示员工')
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('/salary-profiles?'))).toBe(false)
  fireEvent.click(await screen.findByRole('button',{name:'调整薪资'}))
  const heading = await screen.findByText('调整薪资 · 演示员工（0007）', { selector: '.ant-modal-title' })
  const dialog = within(heading.closest<HTMLElement>('[role="dialog"]')!)
  const amount = await dialog.findByLabelText('月薪（元）')
  fireEvent.change(amount,{target:{value:'8123.00'}})
  fireEvent.blur(amount)
  fireEvent.click(dialog.getByRole('button',{name:'另存新档案'}))
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/v1/hr/employees/11/salary-profile',expect.objectContaining({
    monthly_salary:expect.stringMatching(/^8123(\.00)?$/), expected_configuration_token:history.configuration_token,
  })))
})

it.each([hr,{...writer,field_visibility:hr.field_visibility}])('缺少薪资权限或金额许可不显示调薪入口及金额', async user => {
  render(page(user)); await screen.findByText('演示员工')
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  await screen.findByText('演示员工（0007）')
  expect(screen.queryByRole('button',{name:'调整薪资'})).not.toBeInTheDocument()
  expect(screen.queryByLabelText('月薪（元）')).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('/salary-profiles?'))).toBe(false)
})

it('收回金额权限后，迟到的薪资档案回复不能恢复旧表单', async () => {
  const fallback = vi.mocked(api.get).getMockImplementation()!
  let finish!: (value: typeof history) => void
  vi.mocked(api.get).mockImplementation(async path => path.includes('/salary-profiles?')
    ? await new Promise<typeof history>(resolve => { finish = resolve }) as never : fallback(path))
  const view = render(page(writer)); await screen.findByText('演示员工')
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  fireEvent.click(await screen.findByRole('button',{name:'调整薪资'}))
  await screen.findByText('正在重新读取原档案，请稍候…')
  view.rerender(page(hr))
  await act(() => finish(history))
  expect(screen.queryByLabelText('月薪（元）')).not.toBeInTheDocument()
  expect(api.put).not.toHaveBeenCalled()
})
