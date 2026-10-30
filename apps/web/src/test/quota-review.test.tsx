import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { QuotaReviewModal } from '../components/QuotaReviewModal'
import { schedulingApi } from '../api/scheduling'
vi.mock('../api/scheduling', () => ({ schedulingApi: { previewQuotaReview: vi.fn(), confirmQuotaReview: vi.fn() } }))
const preview = { quota_id: 1, year: 2026, granted_days: '5', used_days: '0', reserved_days: '1', managed_used_days: '0', managed_reserved_days: '1', preview_token: 'a'.repeat(64), needs_review: true, last_confirmed_days: null, records: [], reviews: [] }
beforeEach(() => { vi.clearAllMocks(); vi.mocked(schedulingApi.previewQuotaReview).mockResolvedValue(preview) })
function open() { render(<ConfigProvider><App><QuotaReviewModal quotaId={1} label="演示员工 · 2026年 · 年假" onClose={vi.fn()} onSaved={vi.fn()} /></App></ConfigProvider>) }
describe('历史额度明确确认', () => {
  it('不默认猜测金额，填写依据并确认后才允许提交', async () => {
    vi.mocked(schedulingApi.confirmQuotaReview).mockResolvedValue({ id: 1, idempotent: false, message: '已保存' })
    open()
    const input = await screen.findByLabelText('核对后的历史已用天数')
    expect(input).toHaveValue('')
    expect(screen.getByRole('button', { name: '查看确认内容' })).toBeDisabled()
    fireEvent.change(input, { target: { value: '1.25' } })
    fireEvent.change(screen.getByLabelText('核对依据'), { target: { value: '查阅纸质旧账' } })
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: '查看确认内容' }))
    expect(schedulingApi.confirmQuotaReview).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByRole('button', { name: '确认保存' }))
    await waitFor(() => expect(schedulingApi.confirmQuotaReview).toHaveBeenCalledWith(1, { preview_token: preview.preview_token, historical_days: '1.25', reason: '查阅纸质旧账' }))
  }, 15000)
  it('读取失败时不能进入保存确认', async () => {
    vi.mocked(schedulingApi.previewQuotaReview).mockRejectedValue(new Error('无权处理这份资料'))
    open()
    expect(await screen.findByText('无权处理这份资料')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看确认内容' })).toBeDisabled()
    expect(schedulingApi.confirmQuotaReview).not.toHaveBeenCalled()
  })
})
