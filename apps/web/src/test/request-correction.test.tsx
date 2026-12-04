import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi, type MakeupTimeOptions, type MyRequest } from '../api/portal'
import PortalPage from '../pages/PortalPage'
import type { RequestDetail } from '../utils/request-correction'

const makeupTimePath = '/v1/my/makeup-time-options?'

function makeupTimes(path: string): MakeupTimeOptions {
  const query = new URLSearchParams(path.slice(makeupTimePath.length))
  const newYork = query.get('work_date') === '2026-11-01' && query.get('actual_date') === '2026-11-01'
  if (!newYork) return {timezone:null, status:'legacy', options:[]}
  if (query.get('time') !== '01:30') return {timezone:'America/New_York', status:'unique', options:[]}
  return {timezone:'America/New_York', status:'repeated', options:[
    {value:'first', local_time:'2026-11-01T01:30-04:00'},
    {value:'second', local_time:'2026-11-01T01:30-05:00'},
  ]}
}

beforeEach(() => {
  vi.spyOn(api,'get').mockImplementation(async path => {
    if (path.includes('/attendance/summary')) return {summary:{},days:[]} as never
    if (path.includes('makeup-hints')) return {visible:false, allow_both:true, allow_correction:true} as never
    if (path.startsWith(makeupTimePath)) return makeupTimes(path) as never
    if (path.includes('/training/catalog')) return [{plan_id:8,title:'急救培训',approval_required:true,seats_left:1}] as never
    return [] as never
  })
  vi.spyOn(portalApi,'makeupHints').mockResolvedValue({visible:false, allow_both:true, allow_correction:true} as never)
  vi.spyOn(portalApi,'resubmitRequest').mockResolvedValue({instance_id:5,status:'pending',message:'已重新提交'})
  vi.spyOn(portalApi,'createRequest')
})
afterEach(() => {cleanup(); vi.restoreAllMocks()})

async function open(kind: string, form: Record<string, unknown>, overrides: Partial<RequestDetail> = {}) {
  const row: MyRequest = {instance_id:5, business_type:kind,title:'演示申请',can_resubmit:true,status:'rejected',submitted_at:null}
  vi.spyOn(portalApi,'myRequestsPage').mockResolvedValue({total:1,page:1,page_size:50,items:[row]})
  vi.spyOn(portalApi,'requestDetail').mockResolvedValue({...row,form,nodes:[],
    timeline:[{action:'reject',actor_id:6,at:null,comment:'请核对原资料'}], ...overrides})
  render(<App><PortalPage user={{user_id:3,employee_id:3,roles:['employee'],username:'演示员工',permissions:['portal:access']}}/></App>)
  fireEvent.click(await screen.findByRole('tab',{name:'我的申请'}))
  fireEvent.click(await screen.findByText('重新提交',{selector:'button span'}))
  return within(await screen.findByRole('dialog'))
}

async function submit(dialog: ReturnType<typeof within>, detail: Record<string, unknown>) {
  fireEvent.click(dialog.getByText('确认修改并重提'))
  await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(5,detail), {timeout:15000})
  expect(portalApi.createRequest).not.toHaveBeenCalled()
}

it('员工可改外出日期和地点并清空原说明，原单重提', async () => {
  const dialog = await open('outing',{destination:'旧厂区',date:'2026-12-01',start_time:'09:00',end_time:'11:00',note:'先到一厂'})
  const location = await dialog.findByLabelText('目的地')
  expect(location).toHaveValue('旧厂区')
  expect(dialog.getByText('请核对原资料')).toBeInTheDocument()
  fireEvent.change(location,{target:{value:'新厂区'}})
  fireEvent.change(dialog.getByLabelText('日期'),{target:{value:'2026-12-02'}})
  fireEvent.change(dialog.getByLabelText('说明（可选）'),{target:{value:''}})
  await submit(dialog,{destination:'新厂区',date:'2026-12-02',start_time:'09:00',end_time:'11:00',note:null})
})

it.each([false,true])('出差保留原申报方式，是否有明确时刻 %s', async timed => {
  const times = timed ? {time_mode:'specified',start_time:'22:00',end_time:'06:00'} : {}
  const form = {destination:'杭州',start_date:'2026-12-01',end_date:'2026-12-02',...times}
  const dialog = await open('business_trip',form)
  const end = await dialog.findByLabelText('申报结束日期')
  fireEvent.change(end,{target:{value:'2026-12-03'}})
  if (timed) expect(dialog.getByLabelText('申报开始时间')).toHaveValue('22:00')
  else expect(dialog.queryByLabelText('申报开始时间')).not.toBeInTheDocument()
  await submit(dialog,{...form,end_date:'2026-12-03',note:null})
})

it('原培训已结束时须重新选有名额的计划',async () => {
  const dialog = await open('training',{training_plan_id:3,training_plan_name:'原培训'})
  await dialog.findByText('原培训（当前未开放）')
  const confirm = dialog.getByText('确认修改并重提').closest('button')!
  expect(confirm).toBeDisabled()
  fireEvent.mouseDown(dialog.getByLabelText('培训计划').closest('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('急救培训（剩余1个名额）',{selector:'.ant-select-item-option-content'}))
  await waitFor(() => expect(confirm).toBeEnabled())
  await submit(dialog,{training_plan_id:8,note:null})
})

it('双卡申请可以改成只补一张，清除原下班卡',async () => {
  const dialog = await open('makeup',{work_date:'2026-12-01',date:'2026-12-01',time:'09:00',punch_type:'punch_in',
    out_date:'2026-12-01',out_time:'18:00'})
  expect(await dialog.findByLabelText('实际下班时间')).toHaveValue('18:00')
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(makeupTimePath + 'work_date=2026-12-01&actual_date=2026-12-01&time=18%3A00'))
  fireEvent.mouseDown(dialog.getByLabelText('补卡类型').closest('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('上班卡',{selector:'.ant-select-item-option-content'}))
  await waitFor(() => expect(dialog.queryByLabelText('实际下班时间')).not.toBeInTheDocument())
  await submit(dialog,{work_date:'2026-12-01',date:'2026-12-01',time:'09:00',punch_type:'punch_in',
    correct_existing:false,out_date:null,out_time:null,note:null})
})

it('原单重提时换成唯一钟点并取消第二张卡，明确清除两处旧时刻选择',async () => {
  const dialog = await open('makeup', {work_date:'2026-11-01', date:'2026-11-01',
    time:'01:30', time_occurrence:'first', punch_type:'punch_in',
    out_date:'2026-11-01', out_time:'01:30', out_time_occurrence:'second'})
  const first = await dialog.findByRole('combobox', {name:'重复的打卡时刻'})
  const second = await dialog.findByRole('combobox', {name:'重复的下班时刻'})
  expect(first.closest('.ant-select')).toHaveTextContent('第一次（-04:00）')
  expect(second.closest('.ant-select')).toHaveTextContent('第二次（-05:00）')
  fireEvent.change(dialog.getByLabelText('实际上班时间'), {target:{value:'00:30'}})
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(makeupTimePath + 'work_date=2026-11-01&actual_date=2026-11-01&time=00%3A30'))
  fireEvent.mouseDown(dialog.getByLabelText('补卡类型').closest('.ant-select-selector')!)
  fireEvent.click(await screen.findByText('上班卡', {selector:'.ant-select-item-option-content'}))
  await waitFor(() => expect(dialog.queryByRole('combobox',{name:/重复的.*时刻/})).not.toBeInTheDocument())
  await submit(dialog, {work_date:'2026-11-01', date:'2026-11-01', time:'00:30', punch_type:'punch_in',
    time_occurrence:null, out_time_occurrence:null, correct_existing:false, out_date:null, out_time:null, note:null})
})

it('原单状态变化时不开放编辑或重提', async () => {
  const dialog = await open('outing',{}, {status:'approved',can_resubmit:false})
  await dialog.findByText(/状态已变化/)
  expect(dialog.getByText('确认修改并重提').closest('button')).toBeDisabled()
  expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
})
