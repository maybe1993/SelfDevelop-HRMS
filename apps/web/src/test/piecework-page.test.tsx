import { App } from 'antd'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { PIECEWORK_PRICE_MANAGE, type PieceworkVersion } from '../api/piecework'
import PieceworkPage from '../pages/PieceworkPage'

const READ='payroll:piecework_read', WRITE='payroll:piecework_write', REVIEW='payroll:piecework_review'
configure({ asyncUtilTimeout: 90000 })
const who=(permissions:string[], id=2):CurrentUser=>({ user_id:id, username:'合成计件经办', employee_id:11, roles:['configured'], permissions, data_scope_unrestricted:true,
  field_visibility: {'payroll:view_amount': {piecework:'visible'}} })
let row:PieceworkVersion
beforeEach(() => {
  row={ id:21, sheet_id:31, version:1, employee_id:11, employee_no:'PW11', employee_name:'合成员工', period:'2026-11',
    created_by:9, status:'pending', is_latest:true, source_type:'manual', reason:'来源已填', amount:'586.69', created_at:'2026-11-01T00:00:00Z', review:null,
    lines:[{ project:'已保存计件项目', quantity:'250.1250', unit:'件', unit_price:'2.3456', source:'本月产量记录', amount:'586.69' }] }
  vi.spyOn(api,'get').mockImplementation(async path=>{
    if(path.startsWith('/v1/staff-options/piecework'))return { total:1, items:[{ id:11, employee_no:'PW11', name:'合成员工' }] } as never
    if(path.includes('/price-options?'))return { items:[{ id:7, name:'合成部门甲' }], production_months:['2026-11'] } as never
    if(path.includes('/quote?'))return { price_id:99, department_id:7, production_month:'2026-11', scope:'employee',
      effective_period:'2026-10', unit_price:'2.3456' } as never
    if(path.includes('/versions/21'))return {...row} as never
    if(path.includes('/sheets'))return { total:1, items:[{...row}] } as never
    throw new Error('Unexpected path '+path)
  })
  vi.spyOn(api,'post').mockImplementation(async path=>{
    if(path.endsWith('/review'))row={...row,status:'approved',review:{id:41,action:'approved',actor_id:2,reason:'核对数量单价',created_at:'2026-11-02T00:00:00Z'}}
    return {message:'计件操作已保存',version_ids:[22],unchanged:false} as never
  })
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
const page=(user?:CurrentUser|null)=><App><PieceworkPage user={user}/></App>
async function ready(user:CurrentUser){ const view=render(page(user));await screen.findByText('合成员工（PW11）',{}, {timeout:90000});return view }

it.each([undefined,null,who([]),who(['payroll:write']),who(['payroll:read'])])('未开通计件功能时不读取资料：%s',user=>{
  render(page(user));expect(screen.getByTestId('forbidden-state')).toBeInTheDocument();expect(api.get).not.toHaveBeenCalled();expect(api.post).not.toHaveBeenCalled()
  expect(screen.getByText('需要开通：计件资料的查看权限')).toBeInTheDocument()
})
it('只读可查看明细，不显示录入导入审核，也不请求维护名单',async()=>{
  await ready(who([READ]));expect(screen.queryByRole('button',{name:'录入计件资料'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:'导入计件CSV'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'查看明细'}));await screen.findByText('已保存计件项目',{}, {timeout:90000})
  expect(screen.queryByRole('button',{name:'通过审核'})).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:'更正并重新提交'})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([p])=>p.includes('staff-options'))).toBe(false);expect(api.post).not.toHaveBeenCalled()
})
it('只有审核权限也能审核他人资料，不需要薪资维护或录入权限',async()=>{
  await ready(who([REVIEW]));fireEvent.click(screen.getByRole('button',{name:'查看明细'}));await screen.findByText('已保存计件项目',{}, {timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:'通过审核'}));fireEvent.change(screen.getByLabelText('审核说明'),{target:{value:'核对数量单价'}})
  fireEvent.click(screen.getByRole('button',{name:'确认通过'}))
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/payroll/piecework/versions/21/review',{action:'approved',reason:'核对数量单价'}),{timeout:90000})
})
it('即使有审核权限，也不显示审核自己提交资料的按钮',async()=>{
  await ready(who([REVIEW],9));fireEvent.click(screen.getByRole('button',{name:'查看明细'}));await screen.findByText('已保存计件项目',{}, {timeout:90000})
  expect(screen.queryByRole('button',{name:'通过审核'})).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:'退回更正'})).not.toBeInTheDocument()
})
it('选错文件时显示处理方法，不把资料问题误报成网络故障',async()=>{
  await ready(who([WRITE]));await waitFor(()=>expect(screen.getByRole('button',{name:'导入计件CSV'})).toBeEnabled(),{timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:'导入计件CSV'}))
  fireEvent.change(await screen.findByLabelText('选择计件CSV文件'),{target:{files:[new File(['test'],'错误格式.xlsx')]}})
  await screen.findByText('请选择不超过5MB的CSV文件，可在Excel中另存为UTF-8 CSV。',{}, {timeout:90000})
  expect(screen.getByText('未能读取计件文件')).toBeInTheDocument()
  expect(screen.queryByText('加载失败')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
  expect(screen.getByRole('button',{name:'整批提交审核'})).toBeDisabled()
})
async function selectModalOption(dialog: HTMLElement, label: string, value: string) {
  const input = await within(dialog).findByRole('combobox', { name: label })
  await waitFor(() => {
    expect(input).toBeEnabled()
    expect(input).not.toHaveAttribute('aria-disabled', 'true')
  })
  fireEvent.mouseDown(input)
  fireEvent.click(await screen.findByText(value, { selector: '.ant-select-item-option-content' }, { timeout: 90000 }))
}

async function startManual() {
  await ready(who([WRITE]))
  const create = await screen.findByRole('button', { name: '录入计件资料' })
  await waitFor(() => expect(create).toBeEnabled())
  fireEvent.click(create)
  const dialog = await screen.findByRole('dialog')
  await selectModalOption(dialog, '员工', '合成员工（PW11）')
  fireEvent.change(within(dialog).getByLabelText('计件项目'), { target: { value: '零数量项目' } })
  fireEvent.change(within(dialog).getByLabelText('数量'), { target: { value: '0' } })
  fireEvent.change(within(dialog).getByLabelText('来源说明'), { target: { value: '已核对零产量' } })
  fireEvent.change(within(dialog).getByLabelText('本次提交说明'), { target: { value: '明确零数量' } })
  return dialog
}

it('真实表单零数量使用系统单价，携带报价及先前提交编号', async () => {
  const dialog = await startManual()
  expect(within(dialog).queryByLabelText('单价（元）')).not.toBeInTheDocument()
  await selectModalOption(dialog, '实际生产月份', '2026-11')
  await selectModalOption(dialog, '实际工作部门', '合成部门甲')
  const save = within(dialog).getByRole('button', { name: '保存并提交审核' })
  expect(save).toBeDisabled()
  fireEvent.click(within(dialog).getByRole('button', { name: '核对本期单价' }))
  await within(dialog).findByText(/适用单价 2.3456 元（个人单价/)
  expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/quote?') && url.includes('department_id=7') && url.includes('production_month=2026-11'))).toBe(true)
  expect(save).toBeEnabled()
  fireEvent.click(save)
  await waitFor(() => expect(api.post).toHaveBeenCalled())
  const [path, body] = vi.mocked(api.post).mock.calls[0]!
  expect(path).toBe('/v1/payroll/piecework/batches')
  expect(body).toMatchObject({ source_type: 'manual', reason: '明确零数量',
    entries: [{ employee_id: 11, expected_version_id: 21, lines: [{ quantity: '0', department_id: 7,
      production_month: '2026-11', price_id: 99, unit_price: '2.3456' }] }] })
})

it('提交计件资料被拒绝时说明操作和具体原因，保留表单供核对', async () => {
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, {
    code: 'PIECEWORK_REVIEW_REQUIRED', message: '原计件资料已变化，请重新打开核对。',
  }))
  const dialog = await startManual()
  await selectModalOption(dialog, '实际生产月份', '2026-11')
  await selectModalOption(dialog, '实际工作部门', '合成部门甲')
  fireEvent.click(within(dialog).getByRole('button', { name: '核对本期单价' }))
  await within(dialog).findByText(/适用单价 2.3456 元（个人单价/)
  fireEvent.click(within(dialog).getByRole('button', { name: '保存并提交审核' }))
  expect(await within(dialog).findByText('原计件资料已变化，请重新打开核对。')).toBeInTheDocument()
  expect(within(dialog).getByText('提交计件资料时遇到问题')).toBeInTheDocument()
  expect(within(dialog).queryByText('加载失败')).not.toBeInTheDocument()
  expect(within(dialog).getByLabelText('本次提交说明')).toHaveValue('明确零数量')
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('跨月按生产月份筛实际工作部门，缺价阻止提交', async () => {
  const original = vi.mocked(api.get).getMockImplementation()!
  vi.mocked(api.get).mockImplementation(async (...args) => {
    const path = args[0]
    const months = ['2026-10', '2026-11']
    if (path.includes('/price-options?')) return {
      items: path.includes('production_month=2026-10') ? [{ id: 8, name: '合成借调部门' }] : [{ id: 7, name: '合成部门甲' }],
      production_months: months,
    } as never
    if (path.includes('/quote?')) throw new ApiError(409, { code: 'PIECEWORK_REVIEW_REQUIRED', message: '本月没有适用的计件单价，请先设置单价后再提交。' })
    return original(...args)
  })
  const dialog = await startManual()
  expect(within(dialog).getByRole('button', { name: '保存并提交审核' })).toBeDisabled()
  await selectModalOption(dialog, '实际生产月份', '2026-10')
  await selectModalOption(dialog, '实际工作部门', '合成借调部门')
  fireEvent.click(within(dialog).getByRole('button', { name: '核对本期单价' }))
  await within(dialog).findByText('第1条明细：本月没有适用的计件单价，请先设置单价后再提交。')
  expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/quote?') && url.includes('department_id=8') && url.includes('production_month=2026-10'))).toBe(true)
  expect(within(dialog).getByRole('button', { name: '保存并提交审核' })).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})

it('只有单价管理权限也可进入设置，更正按同范围同月旧编号保存', async () => {
  const original = vi.mocked(api.get).getMockImplementation()!
  const saved = { id: 41, project: '合成定价', unit: '件', effective_period: '2026-11',
    scope: 'department', department_id: 7, employee_id: null, unit_price: '3.0000', reason: '合成依据' }
  vi.mocked(api.get).mockImplementation(async (...args) => {
    const path = args[0]
    if (path.includes('/price-departments')) return { items: [{ id: 7, name: '合成部门甲' }], can_manage_company: false } as never
    if (path.includes('/prices?')) return { items: [saved], total: 1 } as never
    return original(...args)
  })
  render(page(who([PIECEWORK_PRICE_MANAGE])))
  await screen.findByText('部门 · 合成部门甲')
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('/sheets?'))).toBe(false)
  fireEvent.click(await screen.findByRole('button', { name: '更正单价' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByLabelText('计件项目')).toBeDisabled()
  fireEvent.change(within(dialog).getByLabelText('单价（元）'), { target: { value: '4.1234' } })
  fireEvent.change(within(dialog).getByLabelText('定价说明'), { target: { value: '月内定价依据复核' } })
  fireEvent.click(within(dialog).getByRole('button', { name: '保存单价' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/v1/payroll/piecework/prices', {
    project: '合成定价', unit: '件', effective_period: '2026-11', department_id: 7,
    employee_id: null, unit_price: '4.1234', reason: '月内定价依据复核', expected_price_id: 41,
  }))
})

it('金额隐藏时单价管理权限也不能读取价格', () => {
  render(page({ ...who([PIECEWORK_PRICE_MANAGE]), field_visibility: {} }))
  expect(screen.getByTestId('forbidden-state')).toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalled()
})
it('收权关闭旧表单，恢复权限不会自动重开',async()=>{
  const view=await ready(who([WRITE]));await waitFor(()=>expect(screen.getByRole('button',{name:'录入计件资料'})).toBeEnabled(),{timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:'录入计件资料'}));await screen.findByRole('dialog')
  view.rerender(page(who([READ])));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000})
  view.rerender(page(who([WRITE])));await screen.findByText('合成员工（PW11）',{}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
it('撤权后的旧明细响应不能重新打开或恢复旧资料',async()=>{
  let finish!:(v:PieceworkVersion)=>void
  vi.mocked(api.get).mockImplementation(async path=>{
    if(path.includes('/price-options?'))return { items:[{ id:7, name:'合成部门甲' }], production_months:['2026-11'] } as never
    if(path.includes('/quote?'))return { price_id:99, department_id:7, production_month:'2026-11', scope:'employee',
      effective_period:'2026-10', unit_price:'2.3456' } as never
    if(path.includes('/versions/21'))return await new Promise<PieceworkVersion>(resolve=>{finish=resolve}) as never
    return (path.includes('staff-options')?{total:1,items:[{id:11,employee_no:'PW11',name:'合成员工'}]}:{total:1,items:[row]}) as never
  })
  const view=await ready(who([WRITE]));fireEvent.click(screen.getByRole('button',{name:'查看明细'}));await screen.findByText('正在读取明细…')
  view.rerender(page(who([READ])));await act(async()=>finish({...row,lines:[{project:'旧响应不得恢复',quantity:'1',unit:'件',unit_price:'1',source:'旧来源'}]}))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(screen.queryByText('旧响应不得恢复')).not.toBeInTheDocument()
})

it('没有金额显示许可时只看状态，不开放录入导入和审核',async()=>{
  row={...row,amount:'***',reason:'***',lines:row.lines?.map(line=>Object.fromEntries(Object.keys(line).map(k=>[k,'***'])) as unknown as NonNullable<PieceworkVersion['lines']>[number])}
  await ready({...who([READ,WRITE,REVIEW]),field_visibility:{}})
  expect(screen.queryByRole('button',{name:'录入计件资料'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:'导入计件CSV'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'查看明细'}));await screen.findByText('提交说明：***',{}, {timeout:90000})
  expect(screen.queryByRole('button',{name:'通过审核'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:'退回更正'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:'更正并重新提交'})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([p])=>p.includes('staff-options'))).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it('只收回金额显示许可也会关闭旧表单，未改变功能权限',async()=>{
  const user=who([READ,WRITE,REVIEW]);const view=await ready(user)
  await waitFor(()=>expect(screen.getByRole('button',{name:'录入计件资料'})).toBeEnabled(),{timeout:90000})
  fireEvent.click(screen.getByRole('button',{name:'录入计件资料'}));await screen.findByRole('dialog')
  row={...row,amount:'***',reason:'***',lines:[]}
  view.rerender(page({...user,field_visibility:{}}))
  await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),{timeout:90000})
  expect(screen.queryByRole('button',{name:'录入计件资料'})).not.toBeInTheDocument()
  view.rerender(page(user));await screen.findByText('合成员工（PW11）',{}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
