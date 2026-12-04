import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { GroupTimezoneEffective } from '../components/GroupTimezoneEffective'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'

const endpoint = '/v1/attendance/settings/group-timezone-effective'
const group = {id:3, name:'纽约组', timezone:'America/New_York', status:'active'}
function page(write: boolean) {
  const user = {user_id:1, username:'演示', employee_id:4, roles:[], permissions:write ? ['attendance:read','attendance:write'] : ['attendance:read']}
  render(<AttendanceAccessProvider user={user}><GroupTimezoneEffective groups={[group]} employees={[{id:4,name:'演示员工'}]} ready /></AttendanceAccessProvider>)
}
async function choose(label: string, option: string) {
  fireEvent.mouseDown(screen.getByRole('combobox',{name:label}).closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(option,{selector:'.ant-select-item-option-content'}))
}
afterEach(() => {cleanup(); vi.restoreAllMocks()})
it('只读人员可按排班日期查询，页面没有登记入口', async () => {
  const get = vi.spyOn(api,'get').mockResolvedValue({effective:null})
  page(false)
  expect(screen.queryByText('从此排班日起采用')).not.toBeInTheDocument()
  await choose('员工','演示员工')
  fireEvent.change(screen.getByLabelText('排班日期'),{target:{value:'2027-03-31'}})
  fireEvent.click(screen.getByText('查询所选员工当日时区'))
  expect(await screen.findByText('这一天没有已登记的员工时区安排。')).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith(endpoint + '?employee_id=4&schedule_date=2027-03-31')
})
it('保存时提交员工、分组当前时区和生效排班日', async () => {
  const post = vi.spyOn(api,'post').mockResolvedValue({unchanged:false,items:[{employee_id:4,timezone:group.timezone,effective_date:'2027-04-01'}]})
  page(true)
  await choose('员工','演示员工')
  fireEvent.change(screen.getByLabelText('排班日期'),{target:{value:'2027-04-01'}})
  await choose('采用哪个分组的时区','纽约组（America/New_York）')
  fireEvent.click(screen.getByText('从此排班日起采用'))
  await waitFor(() => expect(post).toHaveBeenCalledWith(endpoint,{group_id:3,employee_ids:[4],effective_date:'2027-04-01',expected_timezone:group.timezone}))
  expect(await screen.findByText(/已为 1 名员工登记时区/)).toBeInTheDocument()
})
