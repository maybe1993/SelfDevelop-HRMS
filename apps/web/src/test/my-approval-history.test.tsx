import { App } from 'antd'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { portalApi } from '../api/portal'
import { MyApprovalHistory } from '../components/MyApprovalHistory'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('提交人查看同一份申请的补充说明、驳回原因和重新提交记录', async () => {
  const detail = {instance_id:42,business_type:'overtime',status:'pending',form:{},nodes:[],timeline:[
    {action:'step_note',actor_id:1,comment:'已核对工作安排',at:null},
    {action:'reject',actor_id:2,comment:'请更正结束时间',at:null},
    {action:'resubmit',actor_id:3,comment:null,at:null},
  ]}
  const read=vi.spyOn(portalApi,'requestDetail').mockResolvedValue(detail)
  render(<App><MyApprovalHistory id={42} close={()=>{}}/></App>)
  await waitFor(() => expect(screen.getByText('已核对工作安排')).toBeVisible(), {timeout:15000})
  expect(screen.getByText('请更正结束时间')).toBeVisible()
  expect(screen.getByText('修改后重新提交')).toBeVisible()
  expect(read).toHaveBeenCalledWith(42)
})
