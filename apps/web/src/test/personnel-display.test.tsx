import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import type { EmployeeDetail, RosterItem } from '../api/hr'
import HrRosterPage from '../pages/HrRosterPage'
import EmployeesPage from '../pages/EmployeesPage'

const user: CurrentUser = {user_id:7,username:'合成人员经办',employee_id:11,roles:['configured'],
  permissions:['employee:read','employee:write'],field_visibility:{}}
const visible: CurrentUser = {...user,field_visibility:{
  'employee:view_contact':{personnel:'visible'},'employee:view_dates':{personnel:'visible'},
  'employee:view_other_sensitive':{personnel:'visible'}}}
const row: RosterItem = {id:11,employee_no:'FV11',name:'合成人员',department_id:null,department_name:null,
  position_id:null,position_name:null,status:'active',status_label:'在职',hire_date:'***',leave_date:null,
  tenure:{days:'***',years:'***',months:'***',text:'***'},contract:null,phone:'***',email:'***',gender:'male',
  id_card_masked:'***',emergency_contact:'***',emergency_phone:'***'}
const detail: EmployeeDetail = {...row,profile:{gender:'male',birth_date:'***',phone:'***',email:'***',address:'***',
  emergency_contact:'***',emergency_phone:'***',id_card_masked:'***',previous_employer:'***',remark:'***'},contracts:[],lifecycle:[]}
const page = (who: CurrentUser) => <App><HrRosterPage user={who} /></App>
beforeEach(() => {
  vi.spyOn(api,'get').mockImplementation(async path => {
    if (path.startsWith('/v1/hr/roster?') || path.startsWith('/v1/employees?')) return {total:1,items:[row]} as never
    if (path === '/v1/hr/employees/11') return detail as never
    return [] as never
  })
  vi.spyOn(api,'put').mockResolvedValue({message:'合成保存成功'} as never)
})
afterEach(() => {cleanup();vi.restoreAllMocks();sessionStorage.clear()})

it('隐藏人员资料不进入编辑表单，保存其他资料不带遮挡符或清空原值',async () => {
  render(page(user));await screen.findByText('合成人员',{}, {timeout:90000})
  expect(screen.queryByRole('button',{name:/办理入职|转正|调动|离职/})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  fireEvent.click(await screen.findByRole('button',{name:'编辑档案'}, {timeout:90000}))
  expect(screen.queryByLabelText('手机号')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('邮箱')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('备注')).not.toBeInTheDocument()
  expect(screen.getByRole('combobox',{name:'性别'})).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:/保\s*存/}))
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/v1/hr/employees/11/profile',{gender:'male'}), {timeout:90000})
})

it('只收回个人内容显示许可也关闭旧档案编辑，恢复后不重开',async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.startsWith('/v1/hr/roster?')) return {total:1,items:[row]} as never
    if (path === '/v1/hr/employees/11') return {...detail,profile:{...detail.profile,phone:'13812348000',remark:'合成原备注'}} as never
    return [] as never
  })
  const view = render(page(visible));await screen.findByText('合成人员',{}, {timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  fireEvent.click(await screen.findByRole('button',{name:'编辑档案'}, {timeout:90000}))
  expect(screen.getByLabelText('手机号')).toHaveValue('13812348000')
  view.rerender(page(user))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), {timeout:90000})
  expect(screen.queryByDisplayValue('13812348000')).not.toBeInTheDocument()
  view.rerender(page(visible));await screen.findByText('合成人员',{}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.put).not.toHaveBeenCalled()
})

it('收回显示许可后的旧详情请求不能恢复原内容',async () => {
  let finish!: (value: EmployeeDetail) => void
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.startsWith('/v1/hr/roster?')) return {total:1,items:[row]} as never
    if (path === '/v1/hr/employees/11') return await new Promise<EmployeeDetail>(resolve => {finish=resolve}) as never
    return [] as never
  })
  const view = render(page(visible));await screen.findByText('合成人员',{}, {timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:/详情/}))
  await waitFor(() => expect(finish).toBeTypeOf('function'), {timeout:90000})
  view.rerender(page(user))
  await act(async () => {finish({...detail,name:'旧详情不得恢复',profile:{...detail.profile,phone:'13812348000'}})})
  expect(screen.queryByText('旧详情不得恢复（FV11）')).not.toBeInTheDocument()
  expect(screen.queryByText('13812348000')).not.toBeInTheDocument();expect(api.put).not.toHaveBeenCalled()
})

it('基本员工页将隐藏的入职日期显示为遮挡符，不显示无效日期',async () => {
  render(<App><EmployeesPage /></App>);await screen.findByText('合成人员',{}, {timeout:90000})
  expect(screen.getByText('***')).toBeInTheDocument()
  expect(screen.queryByText(/Invalid Date/)).not.toBeInTheDocument()
})

it('花名册只读 HR 能查看授权附件，收回证件查看权限后重新打开详情也不再读取附件', async () => {
  const reader: CurrentUser = {
    ...visible,
    permissions: ['employee:read', 'employee:personnel_attachment_read'],
    field_visibility: { ...visible.field_visibility, 'employee:view_identity': { personnel: 'visible' } },
  }
  const endpoint = '/v1/hr/employees/11/attachments'
  const filename = '演示资格证明.pdf'
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.startsWith('/v1/hr/roster?')) return {total: 1, items: [row]} as never
    if (path === '/v1/hr/employees/11') return detail as never
    if (path === endpoint) return {items: [{id: 'demo', filename, size_bytes: 3, visible_to_employee: false}]} as never
    return [] as never
  })
  const view = render(page(reader))
  fireEvent.click(await screen.findByRole('button', {name: /详情/}))
  fireEvent.click(await screen.findByRole('button', {name: '人事档案附件'}))
  await waitFor(() => expect(screen.getByText(filename)).toBeVisible(), {timeout: 60000})
  expect(screen.queryByLabelText('选择人事档案附件')).not.toBeInTheDocument()
  const restricted: CurrentUser = {
    ...reader, field_visibility: {...reader.field_visibility, 'employee:view_identity': {personnel: 'masked'}},
  }
  view.rerender(page(restricted))
  await waitFor(() => expect(screen.queryByText(filename)).not.toBeInTheDocument())
  fireEvent.click(await screen.findByRole('button', {name: /详情/}))
  await screen.findByText(/查看人事档案附件需能完整查看/)
  expect(screen.queryByRole('button', {name: '人事档案附件'})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.filter(([path]) => path === endpoint)).toHaveLength(1)
}, 120000)
