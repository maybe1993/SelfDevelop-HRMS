import { App, Modal } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
import { AttendanceLocksPanel } from '../components/AttendanceLocksPanel'
import { attendanceTestWriter as writer } from './attendanceTestRender'
import { api } from '../api/client'
vi.mock('antd',async()=>{
 const actual=await vi.importActual<typeof import('antd')>('antd')
 return {...actual,Select:(props:{id?:string;disabled?:boolean;value?:number[];onChange?:(value:number[],options:unknown[])=>void;options?:{value?:string|number;label?:unknown}[]})=><select id={props.id} multiple disabled={props.disabled} value={props.value?.map(String) ?? []}
   onChange={e=>props.onChange?.(Array.from(e.target.selectedOptions).map(o=>Number(o.value)),[])}>
   {(props.options ?? []).map(o=><option key={String(o.value)} value={String(o.value)}>{String(o.label)}</option>)}</select>}
})
const employees=[{id:1,name:'合成人员'}]
const result={complete:true,preview_token:'a'.repeat(64),total:75,page:1,page_size:50,total_projected_absent_minutes:420,
 rows:[{employee_id:1,employee_no:'TEST001',employee_name:'合成人员',date:'2026-11-02',actual_minutes:60,deducted_leave_minutes:0,pending_makeup_minutes:420,projected_absent_minutes:420,issues:[]}]}
const view=(permissions=writer.permissions,company=true)=><App><AttendanceAccessProvider user={{...writer,permissions,data_scope_unrestricted:company}}><AttendanceLocksPanel employees={employees}/></AttendanceAccessProvider></App>
beforeEach(()=>{vi.spyOn(api,'get').mockResolvedValue([]);vi.spyOn(api,'post').mockImplementation(async(path)=>path.endsWith('/preview')?result as never:{} as never)})
afterEach(()=>{cleanup();Modal.destroyAll();vi.restoreAllMocks()})
async function open(){fireEvent.click(await screen.findByRole('button',{name:'锁定具体期间'}));await screen.findByRole('dialog')}
async function fill(){
 fireEvent.change(screen.getByLabelText('名称'),{target:{value:'合成核定'}})
 const employee=screen.getByLabelText('员工') as HTMLSelectElement;employee.options[0].selected=true;fireEvent.change(employee)
 fireEvent.change(screen.getByLabelText('开始日期'),{target:{value:'2026-11-01'}})
 fireEvent.change(screen.getByLabelText('结束日期'),{target:{value:'2026-11-30'}})
 fireEvent.change(screen.getByLabelText('锁定原因'),{target:{value:'合成核对依据'}})
}
it('仅维护账号仍可原样保护现有结果，但没有核定缺卡开关',async()=>{
 render(view(['attendance:write']));await open();await fill()
 expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:'确认锁定'}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/period-locks',expect.objectContaining({employee_ids:[1]})))
 expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty('preview_token')
})
it('同一表单先核对全部范围，确认时带核对凭据',async()=>{
 render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'))
 expect(screen.getByRole('button',{name:'确认锁定'})).toBeDisabled();expect(api.post).not.toHaveBeenCalled()
 fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}))
 await screen.findByText('已核对全部75条考勤，预计核定旷工420分钟；尚未保存')
 expect(screen.getByRole('button',{name:'确认锁定'})).toBeEnabled()
 fireEvent.click(screen.getByRole('button',{name:'确认锁定'}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/v1/attendance/settings/period-locks',expect.objectContaining({preview_token:'a'.repeat(64)})))
})
it('依据不齐不允许核定，取消勾选仍可仅保留原结果',async()=>{
 vi.mocked(api.post).mockResolvedValueOnce({...result,complete:false,preview_token:null,total_projected_absent_minutes:null,rows:[{...result.rows[0],issues:['请先核对人工调整']}]} as never)
 render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}))
 await screen.findByText('请先核对人工调整');expect(screen.getByRole('button',{name:'确认锁定'})).toBeDisabled()
 fireEvent.click(screen.getByRole('checkbox'));expect(screen.getByRole('button',{name:'确认锁定'})).toBeEnabled()
 fireEvent.click(screen.getByRole('button',{name:'确认锁定'}))
 await waitFor(()=>expect(api.post).toHaveBeenCalledTimes(2));expect(vi.mocked(api.post).mock.calls[1][1]).not.toHaveProperty('preview_token')
})
it('改日期立即清旧核对，不能凭旧结果保存',async()=>{
 render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}));await screen.findByText(/已核对全部75条/)
 fireEvent.change(screen.getByLabelText('结束日期'),{target:{value:'2026-12-01'}})
 expect(screen.queryByText(/已核对全部75条/)).not.toBeInTheDocument();expect(screen.getByRole('button',{name:'确认锁定'})).toBeDisabled()
 expect(api.post).toHaveBeenCalledTimes(1)
})
it('关闭表单后旧核对迟到，不恢复核对结果',async()=>{
 let finish!:(value:typeof result)=>void
 vi.mocked(api.post).mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve as typeof finish}))
 render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}));await waitFor(()=>expect(api.post).toHaveBeenCalledTimes(1))
 fireEvent.click(screen.getByRole('button',{name:/返\s*回/}));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 finish(result);await open();expect(screen.queryByText(/已核对全部75条/)).not.toBeInTheDocument()
 expect(screen.getByRole('checkbox')).not.toBeChecked()
})
it('人员范围收窄后旧核对不带回新表单',async()=>{
 let finish!:(value:typeof result)=>void
 vi.mocked(api.post).mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve as typeof finish}))
 const r=render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}));await waitFor(()=>expect(api.post).toHaveBeenCalledTimes(1))
 r.rerender(view(writer.permissions,false));await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 finish(result);r.rerender(view());await open()
 expect(screen.queryByText(/已核对全部75条/)).not.toBeInTheDocument();expect(screen.getByLabelText('名称')).toHaveValue('')
})
it('逐页核对仍明确显示全部范围的合计',async()=>{
 vi.mocked(api.post).mockResolvedValueOnce(result as never).mockResolvedValueOnce({...result,page:2,rows:[{...result.rows[0],date:'2026-11-03'}]} as never)
 render(view());await open();await fill();fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'核对缺卡结果'}));await screen.findByText(/已核对全部75条/)
 fireEvent.click(screen.getByTitle('2'));await screen.findByText('2026-11-03')
 expect(api.post).toHaveBeenLastCalledWith('/v1/attendance/settings/period-locks/preview',expect.objectContaining({page:2,page_size:50}))
 expect(screen.getByText(/已核对全部75条/)).toBeInTheDocument()
})
