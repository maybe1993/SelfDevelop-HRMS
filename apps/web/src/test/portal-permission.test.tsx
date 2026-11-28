import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import PortalPage from '../pages/PortalPage'
import { api, type CurrentUser } from '../api/client'

const user=(permissions:string[]):CurrentUser=>({user_id:9,username:'合成自定义账号',employee_id:3,roles:['custom-role'],permissions})
beforeEach(()=>{
 vi.spyOn(api,'get').mockImplementation(async path=>path.includes('/attendance/summary') ? {period:'2026-11',summary:{worked_days:0,absent_days:0,missing_punch_days:0,late_minutes:0,early_leave_minutes:0,ot_hours:0},days:[]} as never : path.includes('/capabilities') ? {items:[]} as never : [] as never)
 vi.spyOn(api,'post').mockResolvedValue({} as never)
})
afterEach(()=>{cleanup();vi.restoreAllMocks()})
it.each([{permissions:[] as string[]},{permissions:['payroll:read']}])('未开通员工中心时不读取资料、不显示申请或工资入口：$permissions',({permissions})=>{
 render(<App><PortalPage user={user(permissions)} /></App>)
 expect(screen.getByTestId('forbidden-state')).toBeInTheDocument()
 expect(screen.queryByRole('button',{name:/发起申请/})).not.toBeInTheDocument()
 expect(screen.queryByRole('tab',{name:'工资条'})).not.toBeInTheDocument()
 expect(api.get).not.toHaveBeenCalled();expect(api.post).not.toHaveBeenCalled()
})
it('没有当前账号时不读取员工资料',()=>{
 render(<App><PortalPage /></App>);expect(screen.getByTestId('forbidden-state')).toBeInTheDocument();expect(api.get).not.toHaveBeenCalled()
})
it('新账号按员工中心权限进入，不依赖角色名称',async()=>{
 render(<App><PortalPage user={user(['portal:access'])} /></App>)
 expect(await screen.findByRole('tab',{name:'工资条'})).toBeInTheDocument()
 await waitFor(()=>expect(api.get).toHaveBeenCalled())
})
it('收回员工中心权限关闭未提交表单，不再保留可操作入口',async()=>{
 const view=render(<App><PortalPage user={user(['portal:access'])} /></App>)
 fireEvent.click(await screen.findByRole('button',{name:/发起申请/}))
 await screen.findByRole('dialog')
 view.rerender(<App><PortalPage user={user(['payroll:read'])} /></App>)
 expect(screen.getByTestId('forbidden-state')).toBeInTheDocument()
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})
