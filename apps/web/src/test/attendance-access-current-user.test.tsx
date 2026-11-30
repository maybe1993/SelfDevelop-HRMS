import { cleanup, render, screen, fireEvent } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App, type ModalFuncProps } from 'antd'
import type { CurrentUser } from '../api/client'
import { AttendanceAccessProvider, useAttendanceAccess, useAttendanceConfirm } from '../components/AttendanceAccess'
const operations=['write','calculate','import','recalculate','quota','quotaReview','companyWrite','companyCalculate','catalog'] as const
function Probe(){const access=useAttendanceAccess();return <>{operations.map(key=><span key={key} data-testid={key}>{String(access.can(key))}</span>)}</>}
const who=(extra:Partial<CurrentUser>={}):CurrentUser=>({user_id:1,username:'合成权限账号',employee_id:7,is_super:false,permissions:[],roles:[],...extra})
function check(user:CurrentUser|undefined,allowed:readonly string[]){
 render(<AttendanceAccessProvider user={user}><Probe/></AttendanceAccessProvider>)
 for(const key of operations)expect(screen.getByTestId(key)).toHaveTextContent(String(allowed.includes(key)))
}
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it('已关联员工的只读账号不会因员工编号获得维护权',()=>check(who({permissions:['attendance:read']}),['catalog']))
it('未关联员工的重算角色按实际功能开放重算',()=>check(who({employee_id:null,permissions:['attendance:calculate']}),['recalculate']))
it('部门维护角色有操作权也不自动开放公司范围入口',()=>check(who({permissions:['attendance:read','attendance:write','attendance:calculate']}),['write','calculate','recalculate','catalog']))
it('全公司范围必须由服务器明确返回',()=>check(who({permissions:['attendance:write','attendance:calculate'],data_scope_unrestricted:true}),['write','calculate','recalculate','companyWrite','companyCalculate']))
it('明确超级管理员身份生效，不依赖员工编号',()=>check(who({employee_id:null,is_super:true}),operations))
it('角色名称叫管理员不授予管理员权限',()=>check(who({roles:['super_admin']}),[]))
it('没有账号时全部不开放',()=>check(undefined,[]))

it('换账号后已销毁的考勤确认也不能从旧回调提交',()=>{
 const saved:ModalFuncProps[]=[]
 const destroy=vi.fn();const save=vi.fn()
 vi.spyOn(App,'useApp').mockReturnValue({modal:{confirm:(props:ModalFuncProps)=>{saved.push(props);return {destroy}}}} as unknown as ReturnType<typeof App.useApp>)
 function ConfirmProbe(){const modal=useAttendanceConfirm();return <button onClick={()=>modal.confirm({title:'合成确认',onOk:save},'recalculate')}>打开确认</button>}
 const view=(user:CurrentUser)=><AttendanceAccessProvider user={user}><ConfirmProbe/></AttendanceAccessProvider>
 const user=who({permissions:['attendance:calculate']})
 const result=render(view(user));fireEvent.click(screen.getByText('打开确认'));expect(saved).toHaveLength(1)
 result.rerender(view({...user,user_id:2,employee_id:8}))
 expect(destroy).toHaveBeenCalledTimes(1);saved[0]?.onOk?.();expect(save).not.toHaveBeenCalled()
})
