import { App, Modal } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ShiftSettingsPage from '../pages/ShiftSettingsPage'
import AttendanceImportPage from '../pages/AttendanceImportPage'
import { schedulingApi, type Shift } from '../api/scheduling'
import { attendanceImportApi, type PrecheckResult } from '../api/attendance'
import { largeFileApi, type ImportFile } from '../api/attendance-files'
import type { CurrentUser } from '../api/client'
vi.mock('../components/AttendanceCapabilityNotice',()=>({AttendanceCapabilityNotice:()=>null}))
const user=(permissions:string[],roles:string[]=[]):CurrentUser=>({is_super: roles.length > 0, user_id:1,username:'合成账号',employee_id:null,permissions,roles})
const writer=user(['attendance:read','attendance:write'])
const importer=user(['attendance:import'])
const reader=user(['attendance:read'])
const shift:Shift={id:1,code:'demo',name:'合成白班',start_minute:540,end_minute:1080,start_day_offset:0,end_day_offset:0,standard_minutes:480,crosses_midnight:false,break_start_minute:720,break_end_minute:780,late_tolerance_minutes:0,early_tolerance_minutes:0,status:'active',shift_kind:'fixed'}
const report:PrecheckResult={status:'success',total_rows:1,success_rows:1,failed_rows:0,duplicate_rows:0,error_summary:{},errors:[]}
const view=(kind:'shift'|'import',who?:CurrentUser)=> <App>{kind==='shift'?<ShiftSettingsPage user={who}/>:<AttendanceImportPage user={who}/>}</App>
beforeEach(()=>{
 vi.spyOn(schedulingApi,'listShifts').mockResolvedValue([shift,{...shift,id:2,code:'stopped',name:'合成停用班',status:'inactive'}])
 vi.spyOn(schedulingApi,'createShift').mockResolvedValue(shift);vi.spyOn(schedulingApi,'updateShift').mockResolvedValue(shift)
 vi.spyOn(schedulingApi,'enableShift').mockResolvedValue({id:2,message:'已启用'});vi.spyOn(schedulingApi,'deleteShift').mockResolvedValue({message:'已停用'})
 vi.spyOn(attendanceImportApi,'precheck').mockResolvedValue(report)
 vi.spyOn(attendanceImportApi,'commit').mockResolvedValue({status:'success',success_rows:1,duplicate_rows:0,failed_rows:0,batch_no:'demo',errors:[]})
})
afterEach(()=>{cleanup();Modal.destroyAll();vi.restoreAllMocks()})
it.each([
 ['只读',reader,false],['无账号',undefined,false],['维护',writer,true],['仅导入',importer,false],['管理员',user([],['super_admin']),true],
] as const)('班次按维护权限开放：%s',async(_,who,allowed)=>{
 render(view('shift',who));await screen.findByText('合成白班');expect(screen.getByText('合成停用班')).toBeInTheDocument()
 for(const name of ['新增班次','编辑','停用','启用'])expect(!!screen.queryByRole('button',{name:new RegExp('^(?:plus )?'+name+'$')})).toBe(allowed)
 expect(screen.getByRole('button',{name:/刷新/})).toBeInTheDocument()
})
it.each(['权限撤去','切换账号'] as const)('班次%s关闭旧表单，恢复后不重开',async kind=>{
 const r=render(view('shift',writer));fireEvent.click(await screen.findByRole('button',{name:'编辑'}));await screen.findByRole('dialog')
 r.rerender(view('shift',kind==='权限撤去'?reader:{...writer,user_id:2}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 r.rerender(view('shift',writer));await screen.findByText('合成白班');expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(schedulingApi.updateShift).not.toHaveBeenCalled()
})
it('撤去维护权限关闭班次停用确认',async()=>{
 const r=render(view('shift',writer));fireEvent.click(await screen.findByRole('button',{name:'停用'}));await screen.findByRole('dialog')
 r.rerender(view('shift',reader));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());expect(schedulingApi.deleteShift).not.toHaveBeenCalled()
})
it('有维护权限可启用和确认停用班次',async()=>{
 render(view('shift',writer));fireEvent.click(await screen.findByRole('button',{name:'启用'}));await waitFor(()=>expect(schedulingApi.enableShift).toHaveBeenCalledWith(2))
 fireEvent.click(screen.getByRole('button',{name:'停用'}));fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button',{name:/^停\s*用$/}));await waitFor(()=>expect(schedulingApi.deleteShift).toHaveBeenCalledWith(1))
})
it.each([
 ['只读',reader,false],['仅维护',writer,false],['仅重算',user(['attendance:calculate']),false],['无账号',undefined,false],['仅导入',importer,true],['管理员',user([],['system_admin']),true],
] as const)('导入使用独立权限：%s',(_,who,allowed)=>{
 render(view('import',who));expect(!!screen.queryByTestId('import-upload')).toBe(allowed)
 if(!allowed){expect(screen.getByText('当前账号不能导入考勤数据')).toBeInTheDocument();expect(screen.queryByTestId('confirm-import')).not.toBeInTheDocument()}
 expect(attendanceImportApi.precheck).not.toHaveBeenCalled();expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})
function file(text?:Promise<string>){const f=new File([''], '合成打卡.csv',{type:'text/csv'});Object.defineProperty(f,'text',{value:()=>text??Promise.resolve('external_id,employee_no,work_date,punch_minute,punch_type\ndemo,A001,2026-11-03,09:00,punch_in')});return f}
function upload(f=file()){fireEvent.change(document.querySelector('input[type="file"]')!,{target:{files:[f]}})}
it.each([
  ['The requested file could not be read.', '无法读取此文件。请将文件保存到本机，再重新选择 CSV 文件。'],
  ['此文件已移动，请重新选择原文件。', '此文件已移动，请重新选择原文件。'],
])('打卡文件读取失败时显示可操作的说明（%s）', async (detail, expected) => {
  render(view('import', importer))
  const chosen = new File([''], '合成打卡.csv', { type: 'text/csv' })
  Object.defineProperty(chosen, 'text', { value: () => Promise.reject(new DOMException(detail, 'NotReadableError')) })

  upload(chosen)

  expect(await screen.findByText(expected)).toBeInTheDocument()
  expect(screen.getByTestId('import-upload')).toBeInTheDocument()
  expect(attendanceImportApi.precheck).not.toHaveBeenCalled()
  expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})

it('换选文件后不再提示上一个文件的读取错误', async () => {
  render(view('import', importer))
  let rejectRead!: (error: DOMException) => void
  const old = new File([''], '原打卡.csv', { type: 'text/csv' })
  const read = vi.fn(() => new Promise<string>((_, reject) => { rejectRead = reject }))
  Object.defineProperty(old, 'text', { value: read })
  upload(old)
  await waitFor(() => expect(read).toHaveBeenCalled())
  upload()
  await screen.findByTestId('run-precheck')
  await act(async () => { rejectRead(new DOMException('原文件已被移动', 'NotReadableError')) })
  expect(screen.queryByText('原文件已被移动')).not.toBeInTheDocument()
  expect(screen.getByTestId('run-precheck')).toBeInTheDocument()
  expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})

it('从公司的打卡文件中辨认编号、类型和时间，保留工号开头的零', async () => {
  render(view('import', importer))
  upload(file(Promise.resolve('员工编号,打卡类型,考勤日期,打卡时间,记录编号\n001,punch_in,2026-11-03,09:00,R1')))
  fireEvent.click(await screen.findByTestId('run-precheck'))
  await waitFor(() => expect(attendanceImportApi.precheck).toHaveBeenCalledWith([
    { employee_no: '001', punch_type: 'punch_in', work_date: '2026-11-03', punch_minute: '09:00', external_id: 'R1' },
  ]))
})

it('导入前分别说明考勤日期和打卡时间的正确格式', async () => {
  vi.mocked(attendanceImportApi.precheck).mockResolvedValueOnce({
    ...report, total_rows: 2, success_rows: 0, failed_rows: 2, error_summary: { DATE_INVALID: 2 },
    errors: [
      { row_number: 1, external_id: null, field: 'work_date', code: 'DATE_INVALID',
        message: '日期「2026/13/03」格式无法解析', retryable: false },
      { row_number: 2, external_id: null, field: 'punch_minute', code: 'DATE_INVALID',
        message: '时间「28:30」格式无法解析', retryable: false },
    ],
  })

  render(view('import', importer))
  upload(file(Promise.resolve('员工编号,打卡类型,考勤日期,打卡时间,记录编号\n001,punch_in,2026/13/03,09:00,R1\n001,punch_in,2026-11-03,28:30,R2')))
  fireEvent.click(await screen.findByTestId('run-precheck'))

  expect(await screen.findByText('日期或时间格式错误：2 项问题')).toBeInTheDocument()
  const dateRow = screen.getByRole('row', { name: /日期「2026\/13\/03」格式无法解析/ })
  expect(within(dateRow).getByText('日期格式错误')).toBeInTheDocument()
  expect(within(dateRow).getByText('请填写日期，例如 2026-10-05、2026/10/05 或 20261005')).toBeInTheDocument()
  const timeRow = screen.getByRole('row', { name: /时间「28:30」格式无法解析/ })
  expect(within(timeRow).getByText('打卡时间格式错误')).toBeInTheDocument()
  expect(within(timeRow).getByText('请按小时和分钟填写打卡时间，例如 08:30 或 08:30:00')).toBeInTheDocument()
  expect(within(timeRow).getByText('时间「28:30」格式无法解析')).toBeInTheDocument()
  expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})

it('遇到两个可能的工号列时先请管理员选择', async () => {
  render(view('import', importer))
  upload(file(Promise.resolve('员工编号,工号,打卡时间,记录编号,考勤日期\n1,02,09:00,R1,2026-11-03')))
  expect(await screen.findByTestId('run-precheck')).toBeDisabled()
  expect(attendanceImportApi.precheck).not.toHaveBeenCalled()
})
it('大文件重新选择后可继续，确认返回中断时会找回同一张已完成回执', async () => {
  const size = 5001
  const text = ['external_id,employee_no,work_date,punch_minute,punch_type',
    ...Array.from({ length: size }, (_, i) => `r${i},A001,2026-11-03,09:00,punch_in`)].join('\n')
  const chosen = file(Promise.resolve(text))
  Object.defineProperty(chosen, 'arrayBuffer', { value: async () => new TextEncoder().encode(text).buffer })
  let id = ''
  const ready: ImportFile = { client_file_id: '', state: 'ready', total_rows: size, received_chunks: [1,2,3,4,5,6], chunk_size: 1000,
    report: { ...report, total_rows: size, success_rows: size } }
  vi.spyOn(largeFileApi, 'open').mockImplementation(async body => {
    id = body.client_file_id
    return { ...ready, client_file_id: id }
  })
  const send = vi.spyOn(largeFileApi, 'confirm').mockRejectedValueOnce(new Error('暂时没有收到回应'))
  const read = vi.spyOn(largeFileApi, 'read').mockImplementation(async () => ({ ...ready, client_file_id: id,
    state: 'completed', report: { ...report, total_rows: size, success_rows: size, batch_no: 'TEST-5001' } }))
  render(view('import', importer)); upload(chosen)
  fireEvent.click(await screen.findByTestId('run-precheck'))
  fireEvent.click(await screen.findByTestId('confirm-import'))
  expect(await screen.findByText('导入单号 TEST-5001')).toBeInTheDocument()
  expect(send).toHaveBeenCalledTimes(1)
  expect(read).toHaveBeenCalledWith(id)
  expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})
it('独立导入权限可上传、导入前检查并只确认一次写入',async()=>{
 render(view('import',importer));upload();fireEvent.click(await screen.findByTestId('run-precheck'));await screen.findByTestId('confirm-import');expect(attendanceImportApi.commit).not.toHaveBeenCalled()
 fireEvent.click(screen.getByTestId('confirm-import'));await screen.findByText('导入完成');expect(attendanceImportApi.commit).toHaveBeenCalledTimes(1)
 expect(attendanceImportApi.precheck).toHaveBeenCalledWith([{external_id:'demo',employee_no:'A001',work_date:'2026-11-03',punch_minute:'09:00',punch_type:'punch_in'}])
})
it('撤去导入权限清除待确认批次，恢复后只从上传开始',async()=>{
 const r=render(view('import',importer));upload();fireEvent.click(await screen.findByTestId('run-precheck'));await screen.findByTestId('confirm-import')
 r.rerender(view('import',reader));expect(screen.queryByTestId('confirm-import')).not.toBeInTheDocument();r.rerender(view('import',importer));expect(screen.getByTestId('import-upload')).toBeInTheDocument();expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})
it('切换同权限账号也清除上个账号的文件和导入前检查',async()=>{
 const r=render(view('import',importer));upload();await screen.findByTestId('run-precheck');r.rerender(view('import',{...importer,user_id:2}));expect(screen.getByTestId('import-upload')).toBeInTheDocument();expect(screen.queryByTestId('run-precheck')).not.toBeInTheDocument()
})

it('导入回执查询已核对清单，显示三类差异及人工更正', async () => {
  vi.spyOn(attendanceImportApi, 'reconciliation').mockResolvedValue({ local_rows: 2, source_systems: ['browser_csv'] })
  const external = { employee_no: 'A001', punch_minute: 540, punch_type: 'punch_in' }
  const compare = vi.spyOn(attendanceImportApi, 'compare').mockResolvedValue({
    local_rows: 2, external_rows: 2, matched_rows: 0, duplicate_external_rows: 0,
    missing_in_local: 1, missing_in_external: 1, changed_rows: 1, has_difference: true,
    details_truncated: false, note: '请核对原清单。', details: [
      { external_id: 'missing', kind: 'missing_in_local', external, local: null, manually_corrected: false },
      { external_id: 'extra', kind: 'missing_in_external', external: null, local: external, manually_corrected: false },
      { external_id: 'demo', kind: 'changed', external, local: { ...external, punch_minute: 555, source_time_raw: '2026-11-03T09:15:00-05:00', local_timezone: 'America/New_York', occurred_at: '2026-11-03T14:15:00Z' }, manually_corrected: true },
    ],
  })
  render(view('import', importer)); upload()
  fireEvent.click(await screen.findByTestId('run-precheck'))
  fireEvent.click(await screen.findByTestId('confirm-import'))
  fireEvent.click(await screen.findByRole('button', { name: '查看对账差异' }))
  const dialog = within(await screen.findByRole('dialog'))
  const query = dialog.getByRole('button', { name: '查询差异' })
  expect(query).toBeDisabled()
  fireEvent.click(dialog.getByRole('checkbox'))
  fireEvent.click(query)
  expect(await dialog.findByText('发现对账差异')).toBeInTheDocument()
  expect(dialog.getAllByText('系统缺少')).toHaveLength(2)
  expect(dialog.getAllByText('外部清单缺少')).toHaveLength(2)
  expect(dialog.getAllByText('内容不同')).toHaveLength(2)
  expect(dialog.getByText('A001 · 09:15 · 上班打卡 · America/New_York · 原始打卡 2026-11-03T09:15:00-05:00 · 世界标准时间 2026-11-03T14:15:00Z')).toBeInTheDocument()
  expect(dialog.getByText('有')).toBeInTheDocument()
  expect(compare).toHaveBeenCalledWith('2026-11-03', 'browser_csv', [
    { external_id: 'demo', employee_no: 'A001', work_date: '2026-11-03', punch_minute: '09:00', punch_type: 'punch_in' },
  ])
  expect(attendanceImportApi.commit).toHaveBeenCalledTimes(1)
})

it('对已导入的数据可另选清单查询，账号切换会关闭旧对账', async () => {
  vi.spyOn(attendanceImportApi, 'reconciliation').mockResolvedValue({ local_rows: 2, source_systems: ['device'] })
  vi.spyOn(attendanceImportApi, 'compare').mockRejectedValue(new Error('清单超出当前负责范围'))
  const rendered = render(view('import', importer)); upload()
  fireEvent.click(await screen.findByRole('button', { name: '用此文件对账' }))
  const dialog = within(await screen.findByRole('dialog'))
  fireEvent.change(dialog.getByLabelText('导入来源'), { target: { value: 'device' } })
  fireEvent.click(dialog.getByRole('checkbox'))
  fireEvent.click(dialog.getByRole('button', { name: '查询差异' }))
  expect(await dialog.findByText('清单超出当前负责范围')).toBeInTheDocument()
  expect(attendanceImportApi.commit).not.toHaveBeenCalled()
  rendered.rerender(view('import', { ...importer, user_id: 2 }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
it('旧文件读取完成不能带入恢复后的账号',async()=>{
 let resolve!:(s:string)=>void;const pending=new Promise<string>(r=>{resolve=r});const r=render(view('import',importer));upload(file(pending));r.rerender(view('import',reader));r.rerender(view('import',importer))
 await act(async()=>{resolve('external_id,employee_no,work_date,punch_minute\ndemo,A001,2026-11-03,09:00')});expect(screen.getByTestId('import-upload')).toBeInTheDocument();expect(screen.queryByTestId('run-precheck')).not.toBeInTheDocument()
})
it.each(['成功','失败'] as const)('旧导入前检查%s不恢复新账号的批次',async kind=>{
 let resolve!:(v:typeof report)=>void;let reject!:(e:Error)=>void;vi.mocked(attendanceImportApi.precheck).mockImplementation(()=>new Promise((a,b)=>{resolve=a;reject=b}))
 const r=render(view('import',importer));upload();fireEvent.click(await screen.findByTestId('run-precheck'));await waitFor(()=>expect(attendanceImportApi.precheck).toHaveBeenCalledTimes(1));r.rerender(view('import',reader));r.rerender(view('import',importer))
 await act(async()=>{if(kind==='成功')resolve(report);else reject(new Error('旧导入前检查失败'))});expect(screen.getByTestId('import-upload')).toBeInTheDocument();expect(screen.queryByTestId('confirm-import')).not.toBeInTheDocument();expect(screen.queryByText('旧导入前检查失败')).not.toBeInTheDocument();expect(attendanceImportApi.commit).not.toHaveBeenCalled()
})

it('人事可以设置允许延后到岗的分钟数，午休时刻照常', async () => {
  render(view('shift',writer))
  fireEvent.click(await screen.findByRole('button',{name:/新增班次/}))
  const dialog = within(await screen.findByRole('dialog'))
  fireEvent.change(dialog.getByLabelText('班次编码'),{target:{value:'FLEX-DEMO'}})
  fireEvent.change(dialog.getByLabelText('班次名称'),{target:{value:'弹性白班'}})
  fireEvent.mouseDown(dialog.getByLabelText('班次类型'))
  fireEvent.click(await screen.findByText('弹性班次',{selector:'.ant-select-item-option-content'}))
  const minutes=dialog.getByRole('spinbutton',{name:'允许延后到岗'})
  fireEvent.change(minutes,{target:{value:'60'}})
  expect(dialog.getByText(/午休时间照常/)).toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button',{name:/创\s*建/}))
  await waitFor(()=>expect(schedulingApi.createShift).toHaveBeenCalledWith(expect.objectContaining({
    shift_kind:'flexible',flexible_minutes:60,break_start_minute:720,break_end_minute:780,
  })))
})

it('不定时班默认按打卡计时，也能明确选择按排班计出勤', async () => {
  render(view('shift', writer))
  fireEvent.click(await screen.findByRole('button', { name: /新增班次/ }))
  const dialog = within(await screen.findByRole('dialog'))
  fireEvent.change(dialog.getByLabelText('班次编码'), { target: { value: 'FREE-DEMO' } })
  fireEvent.change(dialog.getByLabelText('班次名称'), { target: { value: '不定时演示' } })
  fireEvent.mouseDown(dialog.getByLabelText('班次类型'))
  fireEvent.click(await screen.findByText('不定时班次', { selector: '.ant-select-item-option-content' }))
  expect(dialog.getByRole('radio', { name: '需要打卡' })).toBeChecked()
  expect(dialog.getByText(/缺少上班卡或下班卡时需要补卡/)).toBeInTheDocument()
  expect(dialog.queryByLabelText('迟到容忍（分钟）')).not.toBeInTheDocument()
  fireEvent.click(dialog.getByRole('radio', { name: '不需要打卡' }))
  expect(dialog.getByText(/系统按排班的上下班时间计算出勤/)).toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: /创\s*建/ }))
  await waitFor(() => expect(schedulingApi.createShift).toHaveBeenCalledWith(expect.objectContaining({
    shift_kind: 'free', punch_required: false, break_start_minute: 720, break_end_minute: 780,
  })))
})
