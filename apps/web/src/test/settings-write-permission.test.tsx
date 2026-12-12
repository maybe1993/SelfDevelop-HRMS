import { attendanceOptionsApi } from '../api/attendanceOptions'
import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AttendanceSettingsPage from '../pages/AttendanceSettingsPage'
import OvertimeRulePage from '../pages/OvertimeRulePage'
import { api, orgApi, type CurrentUser } from '../api/client'
import { loadEmployeeCandidates } from '../api/employeeCandidates'
import { hrApi } from '../api/hr'
import { schedulingApi } from '../api/scheduling'
import { attendanceTestWriter as writer, overtimeRuleTestManager } from './attendanceTestRender'
vi.mock('../api/employeeCandidates',()=>({loadEmployeeCandidates:vi.fn().mockResolvedValue([])}))
vi.mock('../components/AttendanceCapabilityNotice',()=>({AttendanceCapabilityNotice:()=>null}))
vi.mock('../components/AttendanceLocksPanel',()=>({AttendanceLocksPanel:()=>null}))
vi.mock('../components/DayOwnershipPanel',()=>({DayOwnershipPanel:()=>null}))
vi.mock('../components/ExemptExecutionPanel',()=>({ExemptExecutionPanel:()=>null}))
vi.mock('../components/ExemptFullPreviewPanel',()=>({ExemptFullPreviewPanel:()=>null}))
vi.mock('../components/ExemptReviewVersionsPanel',()=>({ExemptReviewVersionsPanel:()=>null}))
vi.mock('../components/OutingExecutionPanel',()=>({OutingExecutionPanel:()=>null}))
vi.mock('../components/OutingPunchOverlapPanel',()=>({OutingPunchOverlapPanel:()=>null}))
vi.mock('../components/OvertimeCapPreviewPanel',()=>({OvertimeCapPreviewPanel:()=>null}))
vi.mock('../components/OvertimeCapVersionPanel',()=>({OvertimeCapVersionPanel:()=>null}))
vi.mock('../components/PublicOutingPreviewPanel',()=>({PublicOutingPreviewPanel:()=>null}))
vi.mock('../components/PublicOutingRuleVersionsPanel',()=>({PublicOutingRuleVersionsPanel:()=>null}))
vi.mock('../components/RuleVersionPanel',()=>({RuleVersionPanel:()=>null}))
vi.mock('../components/ScheduleCalendarVersionPanel',()=>({ScheduleCalendarVersionPanel:()=>null}))
vi.mock('../components/ScheduleOverlapPanel',()=>({ScheduleOverlapPanel:()=>null,SCHEDULE_OVERLAP_HINT:'合成说明'}))
vi.mock('../components/ScheduleEditWindowPanel',()=>({ScheduleEditWindowPanel:()=>null}))
vi.mock('../components/SchedulePeriodVersionPanel',()=>({SchedulePeriodVersionPanel:()=>null}))
vi.mock('../components/ScheduleWeekVersionPanel',()=>({ScheduleWeekVersionPanel:()=>null}))
vi.mock('../components/TripExecutionPanel',()=>({TripExecutionPanel:()=>null}))
vi.mock('../components/PublicAttendancePanel',()=>({PublicAttendancePanel:()=>null}))
const readonly:CurrentUser={...writer,permissions:['attendance:read']}
const row={id:1,name:'可读设置',status:'active',target_name:'隔离员工',target_type:'employee',target_id:1,can_manage:true,scope_type:'employee',scope_values:[],rest_kind:'weekly',kind:'outing',start_day:1,end_day:31,enabled:true,locked:false}
beforeEach(()=>{
 vi.spyOn(attendanceOptionsApi,'load').mockResolvedValue({departments:[],positions:[]})
 vi.mocked(loadEmployeeCandidates).mockResolvedValue([])
 vi.spyOn(api,'get').mockResolvedValue([row])
 vi.spyOn(api,'post');vi.spyOn(api,'put');vi.spyOn(api,'delete')
 vi.spyOn(orgApi,'listDepartments').mockResolvedValue([])
 vi.spyOn(hrApi,'listPositions').mockResolvedValue([])
 vi.spyOn(schedulingApi,'listShifts').mockResolvedValue([])
 vi.spyOn(schedulingApi,'overtimeRules').mockResolvedValue([{...row,code:'active',rule_type:'workday'},{...row,id:2,code:'disabled',name:'停用设置',status:'disabled',rule_type:'workday'}] as never)
 vi.spyOn(schedulingApi,'disableOvertimeRule');vi.spyOn(schedulingApi,'enableOvertimeRule')
})
afterEach(()=>{cleanup();Modal.destroyAll();vi.restoreAllMocks()})
const manager=(kind:'settings'|'overtime') => kind==='overtime'?overtimeRuleTestManager:writer
const page=(kind:'settings'|'overtime',user?:CurrentUser)=> <App>{kind==='settings'?<AttendanceSettingsPage user={user}/>:<OvertimeRulePage user={user}/>}</App>
const writes=/创建|新增|添加豁免|编辑|修改|移除|保存锁定标记|清除锁定标记|^启用$|^停用$/
it.each(['工作日历','打卡方式','排班分组','补卡规则','考勤周期','异常提醒','排班合规','综合工时','公出规则','考勤豁免'])('只读考勤设置：%s保留记录而不开放写入',async tab=>{
 render(page('settings',readonly));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('tab',{name:tab}))
 expect(screen.queryAllByRole('button',{name:writes})).toHaveLength(0)
 expect(screen.getAllByText(tab).length).toBeGreaterThan(0)
 expect(api.post).not.toHaveBeenCalled();expect(api.put).not.toHaveBeenCalled();expect(api.delete).not.toHaveBeenCalled()
})

it('打卡方式告诉只读考勤管理员由公司打卡系统核对及导入位置', async () => {
 const get = vi.mocked(api.get)
 const originalGet = get.getMockImplementation()!
 get.mockImplementation(path => path === '/v1/attendance/settings/punch-methods'
   ? Promise.resolve([] as never)
   : originalGet(path))
 render(page('settings', readonly))
 fireEvent.click(await screen.findByRole('tab', { name: '打卡方式' }))
 expect(await screen.findByText('考勤管理员在「考勤管理 → 考勤数据导入」上传公司已核对的打卡记录。')).toBeInTheDocument()
 expect(screen.getByText(/定位、办公网络和拍照也由该系统按公司要求核对/)).toBeInTheDocument()
 expect(screen.getByText('暂无打卡方案资料')).toBeInTheDocument()
 expect(screen.queryByText(/自主签到可并行/)).not.toBeInTheDocument()
 expect(screen.queryByRole('button', { name: '创建打卡方案资料' })).not.toBeInTheDocument()
 expect(api.post).not.toHaveBeenCalled()
})

it('排班分组按范围显示名称，缺少资料时用中文提示', async () => {
 const get = vi.mocked(api.get)
 const originalGet = get.getMockImplementation()!
 vi.mocked(attendanceOptionsApi.load).mockResolvedValue({
   departments: [{id: 9, name: '合成同号部门'}], positions: [{id: 9, name: '合成同号职位'}],
 })
 vi.mocked(loadEmployeeCandidates).mockResolvedValue([{id: 9, name: '合成分组员工'}])
 get.mockImplementation(path => path === '/v1/attendance/settings/groups'
   ? Promise.resolve([
       {...row, name: '员工分组', scope_values: [9, 817], punch_method_ids: [1, 819], specialist_user_id: 823,
         specialist_name: null, calendar_id: 828, default_shift_id: 829},
       {...row, id: 2, name: '职位分组', scope_type: 'position', scope_values: [9], specialist_user_id: null},
     ] as never)
   : originalGet(path))
 render(page('settings', readonly))
 fireEvent.click(await screen.findByRole('tab', {name: '排班分组'}))
 const employeeGroup = await screen.findByRole('row', {name: /员工分组.*合成分组员工/})
 expect(employeeGroup).toHaveTextContent('指定员工：合成分组员工、名称待核对')
 expect(employeeGroup).not.toHaveTextContent('合成同号部门')
 expect(employeeGroup).toHaveTextContent('可读设置、打卡方案名称待核对')
 expect(employeeGroup).toHaveTextContent('排班专员姓名待核对')
 expect(employeeGroup).toHaveTextContent('工作日历名称待核对')
 expect(employeeGroup).toHaveTextContent('班次名称待核对')
 expect(employeeGroup).not.toHaveTextContent(/#(?:817|819|823)/)
 const positionGroup = await screen.findByRole('row', {name: /职位分组.*合成同号职位/})
 expect(positionGroup).toHaveTextContent('指定职位：合成同号职位')
 expect(positionGroup).toHaveTextContent('未指定，由人事负责')
 expect(api.put).not.toHaveBeenCalled()
})

it('有权考勤管理员改原打卡方案名称时保留网络资料和原有选项', async () => {
 const get = vi.mocked(api.get)
 const originalGet = get.getMockImplementation()!
 const wifiEntries = [{ name: '合成备用网', mac: '00:11:22:33:44:66' }]
 get.mockImplementation(path => path === '/v1/attendance/settings/punch-methods'
   ? Promise.resolve([{ id: 9, name: '原办公网络方案', kind: 'wifi', wifi_name: '合成办公网',
       wifi_mac: '00:11:22:33:44:55', wifi_entries: wifiEntries, photo_required: true, is_default: true, enabled: false }] as never)
   : originalGet(path))
 vi.mocked(api.put).mockResolvedValue({ id: 9, message: '已保存' })
 render(page('settings', writer))
 fireEvent.click(await screen.findByRole('tab', { name: '打卡方式' }))
 const old = await screen.findByRole('row', { name: /原办公网络方案/ })
 expect(old).toHaveTextContent('办公网络核对资料')
 expect(old).toHaveTextContent('停用')
 fireEvent.click(within(old).getByRole('button', { name: '编辑' }))
 const dialog = within(await screen.findByRole('dialog', { name: '编辑打卡方案资料' }))
 expect(dialog.getByRole('textbox', { name: '原方案办公网络名称' })).toHaveValue('合成办公网')
 expect(dialog.getByRole('switch', { name: '原方案要求拍照' })).toBeChecked()
 expect(dialog.getByText('需要拍照时，由公司的打卡系统处理。')).toBeInTheDocument()
 fireEvent.change(dialog.getByRole('textbox', { name: '方案名称' }), { target: { value: '改名后的办公网络方案' } })
 fireEvent.click(dialog.getByRole('button', { name: /^保\s*存$/ }))
 await waitFor(() => expect(api.put).toHaveBeenCalledWith('/v1/attendance/settings/punch-methods/9', expect.objectContaining({
   name: '改名后的办公网络方案', kind: 'wifi', wifi_name: '合成办公网', wifi_mac: '00:11:22:33:44:55',
   wifi_entries: wifiEntries, photo_required: true, is_default: true, enabled: false,
 })), { timeout: 90000 })
})

it('排班合规显示具体修改期限，并在编辑时说明要填写的内容', async () => {
 const get = vi.mocked(api.get)
 const originalGet = get.getMockImplementation()!
 get.mockImplementation(path => path === '/v1/attendance/settings/compliances'
   ? Promise.resolve([
       { ...row, name: '提前三天', edit_window: 'next_n_days', edit_window_days: 3 },
       { ...row, id: 2, name: '从今天起', edit_window: 'next_n_days', edit_window_days: 0 },
       { ...row, id: 3, name: '每月截止', edit_window: 'day_of_month', edit_window_days: 25 },
       { ...row, id: 4, name: '缺少截止日', edit_window: 'day_of_month', edit_window_days: null },
     ] as never)
   : originalGet(path))
 render(page('settings', writer))
 fireEvent.click(await screen.findByRole('tab', { name: '排班合规' }))
 expect(await screen.findByText('可修改从今天往后推 3 天起的排班')).toBeInTheDocument()
 expect(screen.getByText('可修改今天及以后的排班')).toBeInTheDocument()
 expect(screen.getByText('每月 25 日截止，截止当天仍可修改上月排班')).toBeInTheDocument()
 expect(screen.getByText('请编辑规则并填写每月截止日。')).toBeInTheDocument()

 fireEvent.click(within(screen.getByRole('row', { name: /提前三天/ })).getByRole('button', { name: '编辑' }))
 const dialog = within(await screen.findByRole('dialog'))
 expect(dialog.getByRole('spinbutton', { name: '提前天数' })).toHaveDisplayValue('3')
 fireEvent.mouseDown(dialog.getByLabelText('排班修改窗口'))
 fireEvent.click(await screen.findByText('每月设一天作为上月排班修改截止日', { selector: '.ant-select-item-option-content' }))
 expect(dialog.getByRole('spinbutton', { name: '每月截止日' })).toBeInTheDocument()
 expect(api.put).not.toHaveBeenCalled()
})

it('只读加班规则保留启用及停用记录，隐藏新增编辑启停',async()=>{
 render(page('overtime',readonly));await screen.findByText('可读设置');expect(screen.getByText('停用设置')).toBeInTheDocument()
 expect(screen.queryAllByRole('button',{name:writes})).toHaveLength(0)
})
it.each(['settings','overtime'] as const)('%s没有账号时默认拒绝写入',async kind=>{
 render(page(kind));await screen.findByText('可读设置');expect(screen.queryAllByRole('button',{name:writes})).toHaveLength(0)
})
it.each(['settings','overtime'] as const)('%s其他业务写权限不能代替考勤写权限',async kind=>{
 render(page(kind,{...readonly,permissions:['attendance:read','leave:write']}));await screen.findByText('可读设置');expect(screen.queryAllByRole('button',{name:writes})).toHaveLength(0)
})
it.each(['settings','overtime'] as const)('%s有权账号可打开表单，权限移除关闭且恢复后不重开',async kind=>{
 const r=render(page(kind,manager(kind)));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('button',{name:kind==='settings'?/创建日历/:/新增/}))
 expect(await screen.findByRole('dialog')).toBeInTheDocument()
 r.rerender(page(kind,readonly));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 r.rerender(page(kind,manager(kind)));await screen.findByText('可读设置');expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
it('移除权限会关闭加班停用确认，旧确认不能继续提交',async()=>{
 const r=render(page('overtime',overtimeRuleTestManager));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('button',{name:'停用'}));expect(await screen.findByRole('dialog')).toBeInTheDocument()
 r.rerender(page('overtime',readonly));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 expect(schedulingApi.disableOvertimeRule).not.toHaveBeenCalled()
})

it.each([undefined,readonly,{...writer,permissions:['leave:write','attendance:read']}])('加班只读账号不读取维护名单，不显示多余的权限错误',async user=>{
 vi.mocked(loadEmployeeCandidates).mockRejectedValue(new Error('不该读取员工维护名单'))
 vi.mocked(attendanceOptionsApi.load).mockRejectedValue(new Error('不该读取维护范围选项'))
 render(page('overtime',user));await screen.findByText('可读设置')
 expect(loadEmployeeCandidates).not.toHaveBeenCalled();expect(attendanceOptionsApi.load).not.toHaveBeenCalled()
 expect(orgApi.listDepartments).not.toHaveBeenCalled();expect(hrApi.listPositions).not.toHaveBeenCalled()
 expect(screen.queryByText('加载失败')).not.toBeInTheDocument()
 expect(screen.queryByText(/员工、部门或职位名单未读全/)).not.toBeInTheDocument()
 expect(screen.getByText('只有获授权的考勤管理员可以维护公司加班规则存档')).toBeInTheDocument()
})
it('只有加班管理专权也可用考勤选项打开维护表单，不依赖人事管理权限',async()=>{
 vi.mocked(attendanceOptionsApi.load).mockResolvedValue({departments:[{id:1,name:'可管理部门'}],positions:[{id:2,name:'可管理职位'}]})
 render(page('overtime',{...overtimeRuleTestManager,permissions:['attendance:overtime_rule_manage']}));await screen.findByText('可读设置')
 await waitFor(()=>expect(screen.getByRole('button',{name:/新增规则/})).toBeEnabled())
 fireEvent.click(screen.getByRole('button',{name:/新增规则/}));expect(await screen.findByRole('dialog')).toBeInTheDocument()
 expect(attendanceOptionsApi.load).toHaveBeenCalled();expect(orgApi.listDepartments).not.toHaveBeenCalled();expect(hrApi.listPositions).not.toHaveBeenCalled()
})

it.each([
 ['排班分组','创建排班分组','部门'],['补卡规则','创建补卡规则','部门'],
 ['考勤周期','创建周期','部门'],['排班合规','创建合规规则','部门'],
 ['综合工时','创建综合工时规则','职位'],['公出规则','创建公出规则','部门'],
])('部门经办的%s必须明确范围，空名单不能保存为全公司',async(tab,button,target)=>{
 render(page('settings',{...writer,data_scope_unrestricted:false}));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('tab',{name:tab}))
 fireEvent.click(screen.getByRole('button',{name:new RegExp(button)}))
 const dialog=await screen.findByRole('dialog')
 fireEvent.change(within(dialog).getByRole('textbox',{name:/名称/}),{target:{value:'部门规则'}})
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(within(dialog).getByText('请选择可管理的'+target,{selector:'.ant-form-item-explain-error'})).toBeInTheDocument(),{timeout:90000})
 expect(api.post).not.toHaveBeenCalled()
 expect(within(dialog).queryByText(/留空 = 全体|留空 = 全部/)).not.toBeInTheDocument()
})

it('公出按职位有明确名单，切换范围会清除旧部门编号',async()=>{
 vi.mocked(attendanceOptionsApi.load).mockResolvedValue({departments:[{id:11,name:'部门甲'}],positions:[{id:22,name:'职位甲'}]})
 vi.mocked(api.post).mockResolvedValue({id:2,message:'已保存'})
 render(page('settings',writer));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('tab',{name:'公出规则'}));fireEvent.click(screen.getByRole('button',{name:/创建公出规则/}))
 const dialog=await screen.findByRole('dialog')
 fireEvent.change(within(dialog).getByRole('textbox',{name:'规则名称'}),{target:{value:'职位公出规则'}})
 fireEvent.mouseDown(within(dialog).getByRole('combobox',{name:'适用范围'}))
 fireEvent.click(await screen.findByText('按部门',{selector:'.ant-select-item-option-content'},{timeout:90000}))
 fireEvent.mouseDown(within(dialog).getByRole('combobox',{name:'适用部门'}))
 fireEvent.click(await screen.findByText('部门甲',{selector:'.ant-select-item-option-content'},{timeout:90000}))
 fireEvent.mouseDown(within(dialog).getByRole('combobox',{name:'适用范围'}))
 fireEvent.click(await screen.findByText('指定职位',{selector:'.ant-select-item-option-content'},{timeout:90000}))
 expect(within(dialog).queryByText('部门甲')).not.toBeInTheDocument()
 fireEvent.mouseDown(within(dialog).getByRole('combobox',{name:'适用职位'}))
 fireEvent.click(await screen.findByText('职位甲',{selector:'.ant-select-item-option-content'},{timeout:90000}))
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/outing-rules',expect.objectContaining({scope_type:'position',scope_values:[22]})),{timeout:90000})
})

it('只改分组名称保留原附加职位和条件关系',async()=>{
 vi.mocked(api.get).mockResolvedValue([{...row,calendar_id:1,scope_type:'employee',scope_values:[1],position_ids:[22],scope_relation:'and',
   punch_method_ids:[1],photo_required:true,outside_policy:'outing',outside_photo:true,outside_face:false}])
 vi.mocked(api.put).mockResolvedValue({id:1,message:'已保存'})
 render(page('settings',writer));await screen.findByText('可读设置')
 fireEvent.click(screen.getByRole('tab',{name:'排班分组'}));fireEvent.click(screen.getByRole('button',{name:'编辑'}))
 const dialog=await screen.findByRole('dialog')
 expect(within(dialog).getByText('保留分组关联的方案资料，实际打卡按公司打卡系统办理。')).toBeInTheDocument()
 await waitFor(()=>expect(within(dialog).getByText('员工姓名待核对')).toBeVisible(),{timeout:15000,interval:120})
 expect(within(dialog).queryByText('留空 = 使用全部打卡方案')).not.toBeInTheDocument()
 fireEvent.change(within(dialog).getByRole('textbox',{name:'分组名称'}),{target:{value:'改名后的分组'}})
 fireEvent.click(within(dialog).getByRole('button',{name:/^保\s*存$/}))
 await waitFor(()=>expect(api.put).toHaveBeenCalledWith('/v1/attendance/settings/groups/1',expect.objectContaining({
   name:'改名后的分组',scope_values:[1],position_ids:[22],scope_relation:'and',
   punch_method_ids:[1],photo_required:true,outside_policy:'outing',outside_photo:true,outside_face:false,
 })),{timeout:90000})
})
