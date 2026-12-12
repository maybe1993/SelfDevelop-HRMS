import { App, Modal } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import DashboardPage from '../pages/DashboardPage'
import { api, type CurrentUser } from '../api/client'
import { portalApi, type TodoItem } from '../api/portal'

const user=(id=3,permissions=['portal:access']):CurrentUser=>({user_id:id,username:'合成账号',employee_id:id,roles:['custom-role'],permissions})
const todo=(kind='leave',title?:unknown):TodoItem=>({node_id:7,instance_id:9,business_type:kind,node_name:'合成审批',applicant_id:3,can_act:true,form:{title},submitted_at:null})
const view=(who=user())=><MemoryRouter><App><DashboardPage user={who}/></App></MemoryRouter>
beforeEach(()=>{
 vi.spyOn(api,'get').mockResolvedValue([] as never)
 vi.spyOn(portalApi,'todo').mockResolvedValue([todo()])
 vi.spyOn(portalApi,'actTodo').mockResolvedValue({message:'合成处理成功'} as never)
})
afterEach(async()=>{cleanup();Modal.destroyAll();await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());vi.restoreAllMocks()})
it.each([undefined,null,'','  '])('旧申请标题%j显示中文申请名',async title=>{
 vi.mocked(portalApi.todo).mockResolvedValue([todo('leave',title)])
 render(view());expect(await screen.findByText('请假申请')).toBeInTheDocument();expect(screen.queryByText('leave')).not.toBeInTheDocument()
})
it('保留实际标题，未知类型也不显示内部代码',async()=>{
 vi.mocked(portalApi.todo).mockResolvedValue([todo('leave','员工填写的标题'),{...todo('internal_unrecognized_code'),node_id:8}])
 render(view());expect(await screen.findByText('员工填写的标题')).toBeInTheDocument();expect(screen.getByText('待核对的申请')).toBeInTheDocument();expect(screen.queryByText('internal_unrecognized_code')).not.toBeInTheDocument()
})
it.each([undefined, null, '  '])('旧待办缺少申请人姓名 %j 时提示待核对', async applicantName => {
 const missingName = todo('leave', '合成旧申请')
 const knownName = todo('leave', '合成新申请')
 vi.mocked(portalApi.todo).mockResolvedValue([
  {...missingName, applicant_id: 927, form: {...missingName.form, applicant_name: applicantName}},
  {...knownName, node_id: 8, form: {...knownName.form, applicant_name: '合成申请人'}},
 ])
 render(view())
 expect(await screen.findByText('申请人：姓名待核对')).toBeVisible()
 expect(screen.getByText('申请人：合成申请人')).toBeVisible()
 expect(screen.queryByText(/#927/)).not.toBeInTheDocument()
})
it('没有员工中心权限不读取待办，也不显示审批按钮',async()=>{
 render(view(user(3,['department:read'])));await screen.findByText('暂无待处理事项')
 expect(portalApi.todo).not.toHaveBeenCalled();expect(screen.queryByRole('button',{name:/通\s*过/})).not.toBeInTheDocument()
})
it('待办读取失败不显示为没有待办，重试可恢复',async()=>{
 vi.mocked(portalApi.todo).mockRejectedValueOnce(new Error('503'))
 render(view());await screen.findByText('待办暂时无法读取，请重试后再确认是否有待处理申请。')
 expect(screen.queryByText('暂无待处理事项')).not.toBeInTheDocument();expect(screen.getByText('待核对')).toBeInTheDocument()
 fireEvent.click(screen.getByRole('button',{name:/重\s*试/}));await screen.findByText('请假申请')
 expect(screen.queryByText('待办暂时无法读取，请重试后再确认是否有待处理申请。')).not.toBeInTheDocument()
})
it.each(['revoke','switch','unmount'])('审批确认打开后%s销毁旧确认，不发请求',async mode=>{
 const v=render(view());fireEvent.click(await screen.findByRole('button',{name:/通\s*过/}));await screen.findByRole('dialog')
 if(mode==='unmount')v.unmount();else v.rerender(view(mode==='revoke'?user(3,[]):user(4)))
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());expect(portalApi.actTodo).not.toHaveBeenCalled()
})
it.each(['success','failure'])('收回权限后旧待办%s不能恢复或显示审批按钮',async mode=>{
 let resolve!:(items:TodoItem[])=>void;let reject!:(e:Error)=>void
 vi.mocked(portalApi.todo).mockImplementationOnce(()=>new Promise((a,b)=>{resolve=a;reject=b}))
 const v=render(view());await waitFor(()=>expect(portalApi.todo).toHaveBeenCalled())
 v.rerender(view(user(3,[])))
 await act(async()=>{if(mode==='success')resolve([todo()]);else reject(new Error('old response'))})
 expect(screen.queryByText('请假申请')).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:/通\s*过/})).not.toBeInTheDocument()
})
