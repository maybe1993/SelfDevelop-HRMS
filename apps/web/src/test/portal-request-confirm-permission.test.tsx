import { App } from 'antd'
import { cleanup,fireEvent,render,screen,waitFor } from '@testing-library/react'
import { afterEach,beforeEach,expect,it,vi } from 'vitest'
import PortalPage from '../pages/PortalPage'
import { api,type CurrentUser } from '../api/client'

const user=(id:number,permissions=['portal:access']):CurrentUser=>({user_id:id,username:'合成账号'+id,employee_id:id,roles:['custom-role'],permissions})
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>path.startsWith('/v1/my/requests/page?')
  ? {total:1,page:1,page_size:50,items:[{instance_id:91,business_type:'leave',title:'合成待批申请',status:'pending',submitted_at:'2026-11-28T09:00:00Z'}]} as never
  : path.includes('/attendance/summary') ? {period:'2026-11',summary:{worked_days:0,absent_days:0,missing_punch_days:0,late_minutes:0,early_leave_minutes:0,ot_hours:0},days:[]} as never
  : path.includes('/capabilities') ? {items:[]} as never : [] as never)
 vi.spyOn(api,'post').mockResolvedValue({} as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
async function openWithdraw(){
 fireEvent.click(await screen.findByRole('tab',{name:'我的申请'}))
 fireEvent.click(await screen.findByRole('button',{name:/^撤\s*回$/}))
 await screen.findByRole('dialog',{name:'撤回该申请？'})
}
it('收回员工中心权限后关闭待确认的撤回操作，不能再提交',async()=>{
 const view=render(<App><PortalPage user={user(3)} /></App>);await openWithdraw()
 view.rerender(<App><PortalPage user={user(3,['payroll:read'])} /></App>)
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 expect(screen.getByTestId('forbidden-state')).toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
it('切换账号后销毁上一账号的撤回确认，不能把旧操作留给新账号',async()=>{
 const view=render(<App><PortalPage user={user(3)} /></App>);await openWithdraw()
 view.rerender(<App><PortalPage user={user(4)} /></App>)
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
 expect(api.post).not.toHaveBeenCalled()
})
