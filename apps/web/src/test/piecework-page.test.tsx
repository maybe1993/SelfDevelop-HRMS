import { App } from 'antd'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import type { PieceworkVersion } from '../api/piecework'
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
  expect(screen.queryByText('加载失败，请检查网络后重试')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
  expect(screen.getByRole('button',{name:'整批提交审核'})).toBeDisabled()
})
it('真实表单保存零数量和准确单价，携带先前提交编号',async()=>{
  await ready(who([WRITE]));const create=await screen.findByRole('button',{name:'录入计件资料'});await waitFor(()=>expect(create).toBeEnabled(),{timeout:90000})
  fireEvent.click(create);const dialog=await screen.findByRole('dialog');fireEvent.mouseDown(within(dialog).getByRole('combobox',{name:'员工'}))
  const option=await screen.findByText('合成员工（PW11）',{selector:'.ant-select-item-option-content'},{timeout:90000});fireEvent.click(option)
  fireEvent.change(within(dialog).getByLabelText('计件项目'),{target:{value:'零数量项目'}})
  fireEvent.change(within(dialog).getByLabelText('数量'),{target:{value:'0'}})
  fireEvent.change(within(dialog).getByLabelText('单价（元）'),{target:{value:'2.3456'}})
  fireEvent.change(within(dialog).getByLabelText('来源说明'),{target:{value:'已核对零产量'}})
  fireEvent.change(within(dialog).getByLabelText('本次提交说明'),{target:{value:'明确零数量'}})
  const save=within(dialog).getByRole('button',{name:'保存并提交审核'});await waitFor(()=>expect(save).toBeEnabled(),{timeout:90000});fireEvent.click(save)
  await waitFor(()=>expect(api.post).toHaveBeenCalled(),{timeout:90000})
  const [path,body]=vi.mocked(api.post).mock.calls[0]!;expect(path).toBe('/v1/payroll/piecework/batches')
  expect(body).toMatchObject({source_type:'manual',reason:'明确零数量',entries:[{employee_id:11,expected_version_id:21,lines:[{quantity:'0',unit_price:'2.3456'}]}]})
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
