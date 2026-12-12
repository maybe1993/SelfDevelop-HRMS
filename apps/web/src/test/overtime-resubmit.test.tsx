import { App } from 'antd'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { portalApi } from '../api/portal'
import { ApiError } from '../api/client'
import { OvertimeResubmitModal } from '../components/OvertimeResubmitModal'
vi.mock('../api/portal', () => ({ portalApi: { requestDetail: vi.fn(), resubmitRequest: vi.fn() } }))
const detail = { instance_id: 5, business_type: 'overtime', status: 'rejected', form: { title: '原加班', ot_date: '2026-11-20', start_time: '19:00', end_time: '21:00', hours: '2', _request: { source_id: 'private' } }, nodes: [], timeline: [] }
describe('员工明确修改加班时段后重提', () => {
  beforeEach(() => vi.resetAllMocks())
  it('读取原单后修改时段，只提交可修改字段；错误保留表单且不宣称成功', async () => {
    vi.mocked(portalApi.requestDetail).mockResolvedValue(detail)
    vi.mocked(portalApi.resubmitRequest).mockRejectedValue(new ApiError(409, { code: 'OVERTIME_CAP_BLOCKED', message: '超过上限，本次未保存' }))
    const close = vi.fn(); const submitted = vi.fn()
    render(<App><OvertimeResubmitModal requestId={5} onClose={close} onSubmitted={submitted} /></App>)
    await waitFor(() => expect(screen.getByLabelText('重提开始时间')).toHaveValue('19:00'))
    fireEvent.change(screen.getByLabelText('重提开始时间'), { target: { value: '19:30' } })
    fireEvent.change(screen.getByLabelText('重提结束时间'), { target: { value: '20:30' } })
    fireEvent.change(screen.getByLabelText('重提加班小时数'), { target: { value: '1' } })
    fireEvent.click(screen.getByRole('button', { name: '确认修改并重提' }))
    await waitFor(() => expect(portalApi.resubmitRequest).toHaveBeenCalledWith(5, { start_time: '19:30', end_time: '20:30', hours: '1' }))
    expect(await screen.findByText('超过上限，本次未保存')).toBeInTheDocument()
    expect(screen.getByText('加班申请未能重新提交')).toBeVisible()
    expect(screen.queryByText('加载失败')).not.toBeInTheDocument()
    expect(close).not.toHaveBeenCalled(); expect(submitted).not.toHaveBeenCalled()
  })
  it('暂未收到提交结果时，提示先到我的申请核对', async () => {
    vi.mocked(portalApi.requestDetail).mockResolvedValue(detail)
    vi.mocked(portalApi.resubmitRequest).mockRejectedValue(new ApiError(503, {
      code: 'SERVICE_UNAVAILABLE', message: '服务暂时不可用，请刷新页面重试。',
    }))
    const close = vi.fn()
    render(<App><OvertimeResubmitModal requestId={5} onClose={close} onSubmitted={vi.fn()} /></App>)
    await waitFor(() => expect(screen.getByLabelText('重提开始时间')).toHaveValue('19:00'))
    fireEvent.click(screen.getByRole('button', { name: '确认修改并重提' }))
    expect(await screen.findByText('暂时无法确认是否已重新提交')).toBeVisible()
    expect(screen.getByText('请到「我的申请」核对，确认未提交后再重试。')).toBeVisible()
    expect(screen.getByLabelText('重提开始时间')).toHaveValue('19:00')
    expect(close).not.toHaveBeenCalled()
    expect(portalApi.resubmitRequest).toHaveBeenCalledTimes(1)
  })
  it('提交人改到另一天时明确提交新的加班日期', async () => {
    vi.mocked(portalApi.requestDetail).mockResolvedValue(detail)
    vi.mocked(portalApi.resubmitRequest).mockResolvedValue({instance_id:5,status:'pending',message:'已重新提交'})
    render(<App><OvertimeResubmitModal requestId={5} onClose={vi.fn()} onSubmitted={vi.fn()}/></App>)
    await waitFor(() => expect(screen.getByLabelText('重提加班日期')).toHaveValue('2026-11-20'))
    fireEvent.change(screen.getByLabelText('重提加班日期'),{target:{value:'2026-11-23'}})
    fireEvent.click(screen.getByRole('button',{name:'确认修改并重提'}))
    await waitFor(()=>expect(portalApi.resubmitRequest).toHaveBeenCalledWith(5,{
      ot_date:'2026-11-23', start_time:'19:00',end_time:'21:00',hours:'2',
    }))
  })
  it('原单已不在驳回状态时不能提交', async () => {
    vi.mocked(portalApi.requestDetail).mockResolvedValue({ ...detail, status: 'approved' })
    render(<App><OvertimeResubmitModal requestId={5} onClose={vi.fn()} onSubmitted={vi.fn()} /></App>)
    expect(await screen.findByText('这张加班申请已不在驳回状态，或原时段无法核对；请刷新后联系HR。')).toBeInTheDocument()
    expect(screen.getByText('暂时无法读取原申请')).toBeVisible()
    expect(screen.getByRole('button', { name: '确认修改并重提' })).toBeDisabled()
    expect(portalApi.resubmitRequest).not.toHaveBeenCalled()
  })
})
