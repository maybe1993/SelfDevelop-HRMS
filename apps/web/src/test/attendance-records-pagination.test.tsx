import { App } from 'antd'
import type { ReactNode } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AttendanceRecordsPage from '../pages/AttendanceRecordsPage'
import { schedulingApi, type RecordDetail, type RecordRow } from '../api/scheduling'
// 页面测试核对请求、数据绑定和详情说明；AntD真实翻页另用Safari实操。
vi.mock('antd', async () => {
 const actual = await vi.importActual<typeof import('antd')>('antd')
 const { forwardRef, useImperativeHandle } = await import('react')
 type TableProps = { dataSource: { id: number }[]; pagination: false | { current?: number; onChange?: (p: number) => void }; columns?: { key?: string; dataIndex?: string; render?: (value: unknown, row: RecordRow) => ReactNode }[]; virtual?: boolean }
 const Table = forwardRef<{ scrollTo: () => void }, TableProps>((p, ref) => {
  useImperativeHandle(ref, () => ({ scrollTo: () => {} }), [])
  return <div data-virtualized={String(!!p.virtual)}>
   {p.dataSource[0] && p.columns?.find(c => c.key === 'act')?.render?.(null, p.dataSource[0] as RecordRow)}
   {p.dataSource[0] && p.columns?.find(c => c.dataIndex === 'remark')?.render?.(null, p.dataSource[0] as RecordRow)}
   <div data-testid="page-data">{p.dataSource.map(r => r.id).join(',')}</div>
   {p.pagination && <><span>当前页{p.pagination.current ?? 1}</span><button onClick={() => p.pagination && p.pagination.onChange?.((p.pagination.current ?? 1) + 1)}>下一页</button></>}
  </div>
 })
 return { ...actual, Table }
})
const daily = (page: number, total = 201) => ({ total, items: Array.from({ length: Math.max(0, Math.min(200, total - (page - 1) * 200)) }, (_, i) => ({ id: (page - 1) * 200 + i + 1 } as RecordRow)) })
const leave = (page: number) => ({ total: 101, items: Array.from({ length: page === 1 ? 100 : 1 }, (_, i) => ({ id: (page - 1) * 100 + i + 1 })) })
const reader = { user_id: 1, username: '合成查询', employee_id: 1, roles: ['custom'], permissions: ['attendance:read', 'leave:read'] }
const open = () => render(<App><AttendanceRecordsPage user={reader} /></App>)
const data = () => screen.getByTestId('page-data').textContent
beforeEach(() => {
 vi.spyOn(schedulingApi, 'records').mockImplementation(async qs => daily(Number(new URLSearchParams(qs).get('page') ?? 1)))
 vi.spyOn(schedulingApi, 'leaves').mockImplementation(async qs => leave(Number(new URLSearchParams(qs).get('page') ?? 1)) as Awaited<ReturnType<typeof schedulingApi.leaves>>)
 vi.spyOn(schedulingApi, 'recalculationStatus').mockResolvedValue({ pending_count: 0, items: [] })
 vi.spyOn(schedulingApi, 'specialRecords').mockResolvedValue({total:0,items:[]})
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('日报第二页请求page=2并显示第201条，不再显示前200条', async () => {
 open(); await screen.findByTestId('page-data')
 expect(screen.getByRole('region', { name: '考勤日报滚动区' })).toHaveAttribute('tabindex', '0')
 expect(screen.getByRole('button', { name: '详情' })).toBeInTheDocument()
 fireEvent.click(screen.getByText('下一页'))
 await waitFor(() => expect(data()).toBe('201'))
 expect(screen.queryByRole('region', { name: '考勤日报滚动区' })).not.toBeInTheDocument()
 expect(new URLSearchParams(vi.mocked(schedulingApi.records).mock.calls.at(-1)![0]).get('page')).toBe('2')
 expect(screen.queryByText(/当前显示前 200 条/)).not.toBeInTheDocument()
})
it('请假超过100条可翻第二页，并从第一页开始', async () => {
 open(); await screen.findByTestId('page-data'); fireEvent.click(screen.getByText('下一页')); await waitFor(() => expect(data()).toBe('201'))
 fireEvent.click(screen.getByText('请假')); await screen.findByText('当前页1'); fireEvent.click(screen.getByText('下一页'))
 await waitFor(() => expect(data()).toBe('101'))
 const qs = new URLSearchParams(vi.mocked(schedulingApi.leaves).mock.calls.at(-1)![0]);expect(qs.get('page')).toBe('2');expect(qs.get('page_size')).toBe('100')
})
it('第二页失败不保留第一页，重试仍取第二页', async () => {
 open(); await screen.findByTestId('page-data');vi.mocked(schedulingApi.records).mockRejectedValueOnce(new Error('offline'))
 fireEvent.click(screen.getByText('下一页')); await screen.findByText('加载失败');expect(screen.queryByTestId('page-data')).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }));await waitFor(() => expect(data()).toBe('201'))
})
it('第二页搜索会回第一页，并保留筛选参数', async () => {
 open(); await screen.findByTestId('page-data');fireEvent.click(screen.getByText('下一页'));await waitFor(() => expect(data()).toBe('201'))
 const input=screen.getByPlaceholderText('姓名 / 工号');fireEvent.change(input,{target:{value:'E002'}});fireEvent.keyDown(input,{key:'Enter',code:'Enter',keyCode:13})
 await waitFor(() => { const qs=new URLSearchParams(vi.mocked(schedulingApi.records).mock.calls.at(-1)![0]);expect(qs.get('keyword')).toBe('E002');expect(qs.get('page')).toBe('1') })
})
it.each(['success','failure'])('切换类型后迟到日报%s不能覆盖请假', async kind => {
 let finish!: (v: ReturnType<typeof daily>) => void;let fail!: (e: Error) => void
 vi.mocked(schedulingApi.records).mockImplementationOnce(() => new Promise((resolve,reject) => {finish=resolve;fail=reject}))
 open();await waitFor(() => expect(schedulingApi.records).toHaveBeenCalled());fireEvent.click(screen.getByText('请假'));await screen.findByTestId('page-data')
 const expected=data();await act(async () => { if(kind==='success') finish(daily(1));else fail(new Error('old failed')) })
 expect(data()).toBe(expected);expect(screen.queryByText('加载失败')).not.toBeInTheDocument()
})
it('总数缩小导致页码越界时读取最新末页，不展示错误页', async () => {
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('下一页'));await waitFor(() => expect(data()).toBe('201'))
 vi.mocked(schedulingApi.records).mockImplementation(async qs => daily(Number(new URLSearchParams(qs).get('page')),1))
 fireEvent.click(screen.getByRole('button',{name:/刷新/}));await waitFor(() => expect(data()).toBe('1'));expect(screen.getByText('当前页1')).toBeInTheDocument()
})
it('当前页重复记录拒绝展示，可用筛选和刷新恢复', async () => {
 vi.mocked(schedulingApi.records).mockResolvedValueOnce({total:2,items:[{id:1},{id:1}] as RecordRow[]})
 open();await screen.findByText('加载失败');expect(screen.queryByTestId('page-data')).not.toBeInTheDocument();expect(screen.getByPlaceholderText('姓名 / 工号')).toBeEnabled()
})

it.each(['success','failure'])('翻页后旧详情%s不打开抽屉或清除新页', async kind => {
 let finish!: (v: Awaited<ReturnType<typeof schedulingApi.recordDetail>>) => void;let fail!: (e: Error) => void
 vi.spyOn(schedulingApi,'recordDetail').mockImplementationOnce(() => new Promise((resolve,reject) => {finish=resolve;fail=reject}))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'));fireEvent.click(screen.getByText('下一页'));await waitFor(() => expect(data()).toBe('201'))
 await act(async () => {if(kind==='success')finish({} as Awaited<ReturnType<typeof schedulingApi.recordDetail>>);else fail(new Error('old detail failed'))})
 expect(data()).toBe('201');expect(screen.queryByText('加载失败')).not.toBeInTheDocument();expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

const special = (page: number) => ({ total: 501, items: Array.from({ length: Math.max(0, Math.min(100, 501 - (page - 1) * 100)) }, (_, i) => ({ id: (page - 1) * 100 + i + 1 })) })
const publicDetail = (record: Partial<RecordDetail['record']> = {}): RecordDetail => ({ record: {
 id:1,employee_id:1,employee_name:'合成员工',employee_no:'COPY01',department_name:null,
 work_date:'2026-11-02',shift_name:'白班',standard_minutes:480,actual_minutes:40,
 workday_ot_minutes:0,restday_ot_minutes:0,holiday_ot_minutes:0,late_minutes:0,
 early_leave_minutes:0,leave_minutes:0,is_absent:false,is_missing_punch:true,exceptions:'missing_punch',
 needs_recalculation:false,outing_minutes:90,trip_minutes:30,
 attendance_result:{processing_kind:'public',standard_minutes:480,actual_minutes:60,late_minutes:0,
  early_leave_minutes:0,leave_minutes:0,is_absent:false,is_missing_punch:true,exceptions:'missing_punch',
  is_full_attendance:false,unproved_minutes:420},
 public_basis:{execution_name:'合成公出核对',execution_version_id:7,day:{coverage:{public_minutes:60,punch_public_overlap_minutes:20}}},
 punch_selection_basis:[{side:'punch_out',expected_minute:1080,selected_minute:1080,source:'csv',record_id:1}],
 ...record,
},punches:[],leaves:[],specials:[] })
it('日报详情分开显示实际迟到分钟和公出处理后的异常', async () => {
 const detail = publicDetail({ actual_late_minutes: 5, late_abnormal: false, late_minutes: 3,
  is_missing_punch: false, exceptions: null, raw_punctuality: { actual_late_minutes: 5, late_abnormal: false } })
 detail.record.attendance_result!.late_minutes = 3
 detail.record.attendance_result!.exceptions = 'late,missing_punch'
 vi.spyOn(schedulingApi, 'recordDetail').mockResolvedValue(detail)
 open()
 await screen.findByTestId('page-data')
 fireEvent.click(screen.getByText('详情'))
 expect(await screen.findByText('迟到 5 分钟')).toBeInTheDocument()
 expect(screen.getByText('缺卡')).toBeInTheDocument()
 expect(screen.getByText(/；无异常。原卡保留/)).toBeInTheDocument()
 expect(screen.queryByText(/迟到3/)).not.toBeInTheDocument()
})
it('加班详情分别显示审批和打卡时段，并列出最后采用的加班分钟',async()=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail({
  workday_ot_minutes:60,
  overtime_basis:{ name:'较短时长规则', version:1, raw_minutes:77, effective_minutes:60,
   basis:'审批与实际打卡分别合计后，按分钟取较短的一项',
   approval_minutes:120, approval_intervals:[[1200,1320]], punch_minutes:77, punch_intervals:[[1080,1157]] },
 }))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 expect(await screen.findByText('120 分钟（20:00 至 22:00）')).toBeInTheDocument()
 expect(screen.getByText('77 分钟（18:00 至 19:17）')).toBeInTheDocument()
 expect(screen.getByText(/原始时长77分钟 → 有效60分钟/)).toBeInTheDocument()
})
it('公出详情说明采用的方案和重复时间，打卡来源使用中文',async()=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail())
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText(/合成公出核对（方案编号7）/)
 expect(screen.getByText(/公出有效覆盖60分钟，与打卡重复20分钟，重复部分只计一次/)).toBeInTheDocument()
 expect(screen.getByText(/下班应打 18:00，采用 18:00（表格导入）/)).toBeInTheDocument()
 expect(screen.getByText(/已按公出有效覆盖计入当天出勤/)).toBeInTheDocument()
 expect(screen.getByText(/90分钟（单列统计）/)).toBeInTheDocument()
 expect(screen.getByText(/30分钟（单列统计）/)).toBeInTheDocument()
 expect(screen.getByText('未达到排班全勤')).toBeInTheDocument()
 expect(screen.queryByText(/尚未并入出勤与工资/)).not.toBeInTheDocument()
})
it('旧单列分钟没有公出结果时，不说已经计入出勤',async()=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail({public_basis:null,attendance_result:null}))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText('本页没有公出出勤处理依据；单列分钟只供统计，是否计入出勤请核对当天方案。')
 expect(screen.getByText(/90分钟（单列统计）/)).toBeInTheDocument()
 expect(screen.queryByText(/已按公出有效覆盖计入当天出勤/)).not.toBeInTheDocument()
})
it('待重算的旧公出结果不能继续显示已经采用，原统计仍供核对',async()=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail({needs_recalculation:true}))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText('当天考勤需要重算，公出是否计入出勤请在重算后核对。')
 expect(screen.getByText(/待重算（原统计90分钟）/)).toBeInTheDocument()
 expect(screen.queryByText(/已按公出有效覆盖计入当天出勤/)).not.toBeInTheDocument()
 expect(screen.queryByText(/公出有效覆盖60分钟/)).not.toBeInTheDocument()
})
it.each([
 ['缺少处理结果',{attendance_result:null}],
 ['只有豁免结果',{attendance_result:{...publicDetail().record.attendance_result!,processing_kind:undefined}}],
 ['缺少公出依据',{public_basis:null}],
 ['依据缺少时段',{public_basis:{execution_name:'合成公出核对',execution_version_id:7,day:{}}}],
 ['重复时长超过公出时长',{public_basis:{execution_name:'合成公出核对',execution_version_id:7,day:{coverage:{public_minutes:60,punch_public_overlap_minutes:61}}}}],
] as const)('公出%s时说明待核对，不把单列分钟当作出勤',async(_,record)=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail(record as unknown as Partial<RecordDetail['record']>))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText('公出出勤依据不完整，暂不能确认是否计入出勤。请联系HR核对方案和来源。')
 expect(screen.getByText(/90分钟（单列统计）/)).toBeInTheDocument()
 expect(screen.queryByText(/已按公出有效覆盖计入当天出勤/)).not.toBeInTheDocument()
})
it('未提供是否需重算的状态时，不自行确认公出结果仍有效',async()=>{
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail({needs_recalculation:undefined}))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText('公出出勤状态待核对，请联系HR核对当天方案和计算结果。')
 expect(screen.queryByText(/已按公出有效覆盖计入当天出勤/)).not.toBeInTheDocument()
})
it('锁定后的公出依据说明核定结果，不冒称工资已发放',async()=>{
 const d=publicDetail();d.record.attendance_result={...d.record.attendance_result!,processing_kind:'closing',absent_minutes:420}
 vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(d)
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('详情'))
 await screen.findByText(/锁定时已按公出有效覆盖核定出勤/)
 expect(screen.getByText('锁定时核定结果')).toBeInTheDocument()
 expect(screen.getByText('420 分钟（只计算仍无出勤依据的时间）')).toBeInTheDocument()
 expect(screen.queryByText(/工资已发放/)).not.toBeInTheDocument()
})
it.each(['外出','出差'])('%s列表说明以当天方案和结果核对，不再说公出一律不影响考勤',async label=>{
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText(label))
 await screen.findByText('外出、出差保留原申请和批准记录。是否计入出勤、是否仍缺卡，请查看当天日报采用的方案和处理结果；单列分钟不能直接作为出勤分钟。')
 expect(screen.queryByText(/不会自动补卡、消除异常或产生工资/)).not.toBeInTheDocument()
})
it.each([['加班','overtime'],['出差','business_trip'],['外出','outing']])('专项%s可读取第501条，筛选保留类型并回首页', async (label,kind) => {
 vi.mocked(schedulingApi.specialRecords).mockImplementation(async qs => special(Number(new URLSearchParams(qs).get('page'))) as Awaited<ReturnType<typeof schedulingApi.specialRecords>>)
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText(label));await screen.findByText('当前页1')
 for(let page=2;page<=6;page++){fireEvent.click(screen.getByText('下一页'));await screen.findByText(`当前页${page}`)}
 expect(data()).toBe('501')
 const input=screen.getByPlaceholderText('姓名 / 工号');fireEvent.change(input,{target:{value:'E002'}});fireEvent.keyDown(input,{key:'Enter',code:'Enter',keyCode:13})
 await screen.findByText('当前页1');const qs=new URLSearchParams(vi.mocked(schedulingApi.specialRecords).mock.calls.at(-1)![0]);expect(qs.get('page')).toBe('1');expect(qs.get('page_size')).toBe('100');expect(qs.get('keyword')).toBe('E002');expect(qs.get('special_type')).toBe(kind)
})
it('专项第二页失败清旧页，原页重试恢复',async()=>{
 vi.mocked(schedulingApi.specialRecords).mockImplementation(async qs=>special(Number(new URLSearchParams(qs).get('page'))) as Awaited<ReturnType<typeof schedulingApi.specialRecords>>)
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('外出'));await screen.findByText('当前页1');vi.mocked(schedulingApi.specialRecords).mockRejectedValueOnce(new Error('offline'))
 fireEvent.click(screen.getByText('下一页'));await screen.findByText('加载失败');expect(screen.queryByTestId('page-data')).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByText('当前页2');expect(data()?.split(',')[0]).toBe('101')
})
it.each(['success','failure'])('切换专项类型后旧请求%s不覆盖新列表',async kind=>{
 let finish!:(v:Awaited<ReturnType<typeof schedulingApi.specialRecords>>)=>void;let fail!:(e:Error)=>void
 vi.mocked(schedulingApi.specialRecords).mockImplementationOnce(()=>new Promise((resolve,reject)=>{finish=resolve;fail=reject}))
 open();await screen.findByTestId('page-data');fireEvent.click(screen.getByText('外出'));await waitFor(()=>expect(schedulingApi.specialRecords).toHaveBeenCalled());fireEvent.click(screen.getByText('出差'));await screen.findByTestId('page-data')
 await act(async()=>{if(kind==='success')finish(special(6) as Awaited<ReturnType<typeof schedulingApi.specialRecords>>);else fail(new Error('old special'))})
 expect(data()).toBe('');expect(screen.queryByText('加载失败')).not.toBeInTheDocument()
})

it('不定时班的日报分别显示成对打卡和仍要补卡的部分', async () => {
  vi.spyOn(schedulingApi, 'recordDetail').mockResolvedValue(publicDetail({
    normal_time_basis: { mode: 'paired_punches', intervals: [[1320, 1530]], unpaired: true },
  }))
  open()
  await screen.findByTestId('page-data')
  fireEvent.click(screen.getByText('详情'))
  await screen.findByText(/22:00 至 次日 01:30.*还有打卡未配对，需要补卡/)
})

it('夏令时结束的日报详情同时显示约定工时和按真实时间核定的出勤', async () => {
  vi.spyOn(schedulingApi,'recordDetail').mockResolvedValue(publicDetail({
    normal_time_basis:{policy:'daily-elapsed-time-v1',local_timezone:'America/New_York',standard_minutes:480,actual_minutes:540},
  }))
  open()
  fireEvent.click(await screen.findByText('详情'))
  expect(await screen.findByText('本班按 America/New_York 当地时间排班。排班应出勤 8 小时，按实际经过时间计入出勤 9 小时。')).toBeInTheDocument()
})

it('补卡撤销需要维护权限，确认时改为只读立即关闭且重新打开不显示撤销', async () => {
 const user = { user_id: 2, username: '合成账号', employee_id: 2, roles: ['custom'], permissions: ['attendance:read', 'attendance:write'] }
 const view = (permissions: string[]) => <App><AttendanceRecordsPage user={{ ...user, permissions }} /></App>
 const detail = publicDetail()
 detail.punches = [{ id: 7, punch_type: '上班', time: '09:00', source_system: 'makeup_approval', manually_corrected: false, remark: null, can_revoke: true }]
 vi.spyOn(schedulingApi, 'recordDetail').mockResolvedValue(detail)
 const revoke = vi.spyOn(schedulingApi, 'revokeMakeup')
 const page = render(view(user.permissions))
 fireEvent.click(await screen.findByText('详情'))
 fireEvent.click(await screen.findByText('撤销补卡'))
 await screen.findByLabelText('撤销原因')
 page.rerender(view(['attendance:read']))
 await waitFor(() => expect(screen.queryByLabelText('撤销原因')).not.toBeInTheDocument())
 fireEvent.click(await screen.findByText('详情'))
 await screen.findByText('未达到排班全勤')
 expect(screen.queryByText('撤销补卡')).not.toBeInTheDocument()
 expect(revoke).not.toHaveBeenCalled()
}, 30000)

it.each([false, true])('仅有考勤权限不展示请假明细，并按重算权限指路 %s', async calculate => {
 const user = { ...reader, permissions: calculate ? ['attendance:read', 'attendance:calculate'] : ['attendance:read'] }
 vi.mocked(schedulingApi.recalculationStatus).mockResolvedValue({ pending_count: 1, items: [] })
 const detail = publicDetail()
 detail.specials_by_type = { overtime: [], business_trip: [], outing: [], compensatory: [
   { id: 8, start_date: '2026-11-02', end_date: '2026-11-02', hours: 1, reason: '仅供核对的旧调休事由' },
 ] }
 vi.spyOn(schedulingApi, 'recordDetail').mockResolvedValue(detail)
 render(<App><AttendanceRecordsPage user={user} /></App>)
 await screen.findByTestId('page-data')
 expect(screen.queryByText('请假')).not.toBeInTheDocument()
 expect(screen.getByText(calculate ? /重算当天/ : /请联系考勤管理员核对排班/)).toBeInTheDocument()
 fireEvent.click(screen.getByText('详情'))
 await screen.findByText('未达到排班全勤')
 expect(screen.queryByText('请假记录')).not.toBeInTheDocument()
 expect(screen.queryByText('调休')).not.toBeInTheDocument()
 expect(screen.queryByText('仅供核对的旧调休事由')).not.toBeInTheDocument()
 expect(schedulingApi.leaves).not.toHaveBeenCalled()
})

it('只有请假查看权限时直接进入日报也不读取考勤或名单', () => {
 render(<App><AttendanceRecordsPage user={{ ...reader, permissions: ['leave:read'] }} /></App>)
 expect(screen.getByText(/当前账号没有查看考勤的权限/)).toBeInTheDocument()
 expect(schedulingApi.records).not.toHaveBeenCalled()
 expect(schedulingApi.leaves).not.toHaveBeenCalled()
 expect(schedulingApi.recalculationStatus).not.toHaveBeenCalled()
})
