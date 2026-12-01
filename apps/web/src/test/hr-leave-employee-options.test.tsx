import { App } from 'antd'
import dayjs from 'dayjs'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SchedulePage from '../pages/SchedulePage'
import { scheduleApi } from '../api/schedule'

vi.mock('../components/SchedulePeriodWarnings', () => ({ SchedulePeriodWarnings: () => null }))
vi.mock('../components/ScheduleWeeklyWarnings', () => ({ ScheduleWeeklyWarnings: () => null }))
const staff = [{ id: 11, employee_no: 'L11', name: '员工甲' }, { id: 12, employee_no: 'L12', name: '员工乙' }]
const study = { key: 'company_study', name: '学习假' }
const family = { key: 'company_family', name: '家庭照护假' }
const save = () => screen.getByRole('button', { name: /保\s*存/ })
beforeEach(() => {
  vi.spyOn(scheduleApi, 'listSchedule').mockResolvedValue({ items: [] })
  vi.spyOn(scheduleApi, 'employees').mockResolvedValue({ total: 2, items: staff })
  vi.spyOn(scheduleApi, 'shifts').mockResolvedValue([])
  vi.spyOn(scheduleApi, 'leaves').mockResolvedValue({ total: 1, items: [{ id: 31, employee_id: 11,
    employee_name: '员工甲', leave_type: study.key, leave_type_label: study.name, start_date:'2027-03-01',
    end_date:'2027-03-01', start_minute:540, end_minute:570, leave_days:0.0625, reason:null, status:'pending' }] })
  vi.spyOn(scheduleApi, 'createLeave').mockResolvedValue({ id: 11, message: '已保存' })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function open() {
  render(<App><SchedulePage user={{ is_super: false, user_id: 1, username: '人事', employee_id: null,
    roles: [], permissions: ['leave:read', 'leave:write'] }} /></App>)
  fireEvent.click(await screen.findByText('请假记录'))
  await screen.findByText('2027-03-01 09:00 至 2027-03-01 09:30')
  fireEvent.click(await screen.findByRole('button', { name: /代录请假/ }))
  await screen.findByRole('dialog')
  await waitFor(() => expect(screen.getByLabelText('员工')).toBeEnabled())
}
async function choose(label: string, value: string) {
  fireEvent.mouseDown(screen.getByLabelText(label))
  fireEvent.click(await screen.findByText(value, { selector: '.ant-select-item-option-content' }))
}
async function selectDay() {
  const day = dayjs().date(10).format('YYYY-MM-DD')
  fireEvent.mouseDown(document.querySelector('.ant-picker-range input')!)
  fireEvent.click(document.querySelector('.ant-picker-range input')!)
  const cell = () => document.querySelector('.ant-picker-cell-in-view[title="' + day + '"]')
  await waitFor(() => expect(cell()).not.toBeNull())
  fireEvent.click(cell()!)
  fireEvent.click(cell()!)
  return day
}
it('换员工清除原选择，忽略上一次未完成的名单，读取失败时允许重试', async () => {
  let resolve!: (reply: {items: typeof study[]}) => void
  const read = vi.spyOn(scheduleApi, 'leaveOptions')
    .mockImplementationOnce(() => new Promise(r => { resolve = r }))
    .mockRejectedValueOnce(new Error('员工假别暂时无法读取'))
    .mockResolvedValueOnce({ items: [family] })
    .mockResolvedValueOnce({ items: [] })
  await open()
  expect(save()).toBeDisabled()
  expect(read).not.toHaveBeenCalled()
  await choose('员工', 'L11 员工甲')
  await choose('员工', 'L12 员工乙')
  expect(await screen.findByText('未能读取该员工可代录的假别。')).toBeInTheDocument()
  await act(async () => resolve({ items: [study] }))
  expect(save()).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name:'重新读取假别' }))
  await waitFor(() => expect(screen.getByLabelText('假别')).toBeEnabled())
  await choose('假别', family.name)
  expect(save()).toBeEnabled()
  await choose('员工', 'L11 员工甲')
  expect(await screen.findByText('该员工当前没有可代录的假别，请核对假期设置。')).toBeInTheDocument()
  expect(save()).toBeDisabled()
  expect(within(screen.getByRole('dialog')).queryByText(family.name, {selector: '.ant-select-selection-item'})).not.toBeInTheDocument()
  expect(read.mock.calls.map(a => a[0])).toEqual([11,12,12,11])
})
it.each([['09:00','09:30',540,570], ['00:00','24:00',0,1440]] as const)(
  '按员工和日期代录 %s 到 %s，保存实际时段', async (start, end, first, last) => {
    vi.spyOn(scheduleApi, 'leaveOptions').mockResolvedValue({ items: [study] })
    await open()
    await choose('员工', 'L11 员工甲')
    await waitFor(() => expect(screen.getByLabelText('假别')).toBeEnabled())
    await choose('假别', study.name)
    const day = await selectDay()
    expect(screen.getByLabelText('开始时间')).toHaveValue('00:00')
    expect(screen.getByLabelText('结束时间')).toHaveValue('24:00')
    if (start !== '00:00') {
      fireEvent.change(screen.getByLabelText('开始时间'), { target: { value: start } })
      fireEvent.change(screen.getByLabelText('结束时间'), { target: { value: '08:00' } })
      fireEvent.click(save())
      await screen.findByText('同一天请假的结束时间要晚于开始时间。')
      expect(scheduleApi.createLeave).not.toHaveBeenCalled()
      fireEvent.change(screen.getByLabelText('结束时间'), { target: { value: end } })
    }
    expect(screen.queryByLabelText('请假天数')).not.toBeInTheDocument()
    fireEvent.click(save())
    await waitFor(() => expect(scheduleApi.createLeave).toHaveBeenCalledWith({ employee_id:11, leave_type:study.key,
      start_date:day, end_date:day, start_minute:first, end_minute:last, calculate_from_times:true, reason:undefined }))
  })
