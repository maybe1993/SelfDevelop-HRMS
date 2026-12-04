import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { GroupTimezoneEffective } from '../components/GroupTimezoneEffective'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'

const endpoint = '/v1/attendance/settings/group-timezone-effective'
const group = {id:3, name:'纽约组', timezone:'America/New_York', status:'active'}
function page(write: boolean) {
  const user = {user_id:1, username:'演示', employee_id:4, roles:[], permissions:write ? ['attendance:read','attendance:write'] : ['attendance:read']}
  const employees = [{id:4,name:'演示员工'},{id:5,name:'同部门员工'}]
  render(<AttendanceAccessProvider user={user}><GroupTimezoneEffective groups={[group]} employees={employees} ready /></AttendanceAccessProvider>)
}
async function choose(label: string, option: string) {
  fireEvent.mouseDown(screen.getByRole('combobox',{name:label}).closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(option,{selector:'.ant-select-item-option-content'}))
}
afterEach(() => {cleanup(); vi.restoreAllMocks()})
it('只读人员按排班日期单选查询，换选另一名员工后仍可直接查询', async () => {
  const get = vi.spyOn(api,'get').mockResolvedValue({effective:null})
  page(false)
  expect(screen.queryByText('从此排班日起采用')).not.toBeInTheDocument()
  await choose('员工','演示员工')
  await choose('员工','同部门员工')
  fireEvent.change(screen.getByLabelText('排班日期'),{target:{value:'2027-03-31'}})
  fireEvent.click(screen.getByText('查询所选员工当日时区'))
  expect(await screen.findByText('这一天没有已登记的员工时区安排。')).toBeInTheDocument()
  expect(get).toHaveBeenCalledExactlyOnceWith(endpoint + '?employee_id=5&schedule_date=2027-03-31')
})
it('经办可为多名员工登记时区，提交分组当前时区和生效排班日', async () => {
  const items = [4, 5].map(employee_id => ({employee_id, timezone:group.timezone, effective_date:'2027-04-01'}))
  const post = vi.spyOn(api,'post').mockResolvedValue({unchanged:false,items})
  page(true)
  expect(screen.getByText('查询时选择 1 人，每次登记最多 200 人。')).toBeInTheDocument()
  await choose('员工','演示员工')
  fireEvent.click(await screen.findByText('同部门员工',{selector:'.ant-select-item-option-content'}))
  fireEvent.change(screen.getByLabelText('排班日期'),{target:{value:'2027-04-01'}})
  expect(screen.getByRole('button',{name:'查询所选员工当日时区'})).toBeDisabled()
  await choose('采用哪个分组的时区','纽约组（America/New_York）')
  fireEvent.click(screen.getByText('从此排班日起采用'))
  await waitFor(() => expect(post).toHaveBeenCalledWith(endpoint,{group_id:3,employee_ids:[4,5],effective_date:'2027-04-01',expected_timezone:group.timezone}))
  expect(await screen.findByText(/已为 2 名员工登记时区/)).toBeInTheDocument()
})
