import { Form, Input } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MakeupTimeChoice } from '../components/MakeupTimeChoice'
import { portalApi } from '../api/portal'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

function form(onFinish: (fields: object) => void) {
  return render(<Form initialValues={{punch_work_date:'2026-11-01', punch_date:'2026-11-01', punch_time:'01:30'}}
    onFinish={onFinish}>
    <Form.Item name="punch_work_date"><Input aria-label="排班日期" type="date" /></Form.Item>
    <Form.Item name="punch_date"><Input aria-label="实际日期" type="date" /></Form.Item>
    <Form.Item name="punch_time"><Input aria-label="实际钟点" type="time" /></Form.Item>
    <MakeupTimeChoice />
    <button type="submit">提交</button>
  </Form>)
}

it('重复钟点要求员工选明确的一次，改为唯一钟点时清除原选择', async () => {
  const options = vi.spyOn(portalApi, 'makeupTimeOptions').mockResolvedValueOnce({
    timezone:'America/New_York', status:'repeated',
    options:[{value:'first',local_time:'2026-11-01T01:30-04:00'},{value:'second',local_time:'2026-11-01T01:30-05:00'}],
  }).mockResolvedValue({timezone:'America/New_York',status:'unique',options:[]})
  const submit = vi.fn()
  form(submit)
  const choice = await screen.findByRole('combobox',{name:'重复的打卡时刻'})
  fireEvent.click(screen.getByRole('button',{name:'提交'}))
  await screen.findByText('请选择第一次或第二次出现的时刻。')
  expect(submit).not.toHaveBeenCalled()
  fireEvent.mouseDown(choice.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('第二次（-05:00）',{selector:'.ant-select-item-option-content'}))
  fireEvent.click(screen.getByRole('button',{name:'提交'}))
  await waitFor(() => expect(submit).toHaveBeenLastCalledWith(expect.objectContaining({punch_time_occurrence:'second'})))
  fireEvent.change(screen.getByLabelText('实际钟点'),{target:{value:'03:15'}})
  await waitFor(() => expect(options).toHaveBeenLastCalledWith('2026-11-01','2026-11-01','03:15'))
  await waitFor(() => expect(screen.queryByRole('combobox',{name:'重复的打卡时刻'})).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button',{name:'提交'}))
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(2))
  expect(submit.mock.lastCall?.[0].punch_time_occurrence).toBeUndefined()
})
