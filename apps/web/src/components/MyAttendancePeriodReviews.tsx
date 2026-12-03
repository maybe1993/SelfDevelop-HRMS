import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Input, Modal, Pagination, Space } from 'antd'
import { periodReviewApi, type PeriodResponseAction, type PeriodReview } from '../api/attendance-period-reviews'
import { useCurrentPage } from '../utils/use-current-page'
import { PeriodReviewSummary } from './PeriodReviewSummary'

export function MyAttendancePeriodReviews() {
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<{ items: PeriodReview[]; total: number }>()
  const [error, setError] = useState('')
  const [selection, setSelection] = useState<{ review: PeriodReview; action: PeriodResponseAction }>()
  const [history, setHistory] = useState<PeriodReview[]>()
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [requestError, setRequestError] = useState('')
  const { message } = App.useApp()
  const alive = useCurrentPage()

  useEffect(() => {
    let current = true
    setError('')
    void periodReviewApi.mine(page).then(data => { if (current) setResult(data) })
      .catch((cause: Error) => { if (current) setError(cause.message) })
    return () => { current = false }
  }, [page])

  function open(review: PeriodReview, action: PeriodResponseAction) {
    setSelection({ review, action })
    setComment('')
    setRequestError('')
  }

  async function respond() {
    if (busy || !selection) return
    const { review, action } = selection
    setBusy(true)
    setRequestError('')
    try {
      const updated = await periodReviewApi.respond(review.id, {
        revision_id: review.revision_id, action, ...(action === 'feedback' ? { comment: comment.trim() } : {}),
      })
      if (!alive()) return
      setResult(previous => previous && { ...previous, items: previous.items.map(row => row.id === updated.id ? updated : row) })
      setSelection(undefined)
      message.success(action === 'feedback' ? '异议已提交' : '考勤已确认')
    } catch (cause) {
      if (alive()) setRequestError(cause instanceof Error ? cause.message : '回复未保存，请刷新后再试。')
    } finally {
      if (alive()) setBusy(false)
    }
  }

  async function showHistory(review: PeriodReview) {
    try {
      const items = await periodReviewApi.history(review.id, true)
      if (alive()) setHistory(items)
    } catch (cause) {
      if (alive()) message.error(cause instanceof Error ? cause.message : '暂时无法读取历史版本。')
    }
  }

  if (error) return <Alert type="error" showIcon message={error} />
  if (!result?.total) return null
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }}>
    {result.items.map(review => <Card key={review.id} size="small" title="周期考勤确认">
      <PeriodReviewSummary review={review} />
      <Space wrap style={{ marginTop: 12 }}>
        {review.can_respond && <>
          <Button type="primary" onClick={() => open(review, 'confirmed')}>确认考勤</Button>
          <Button onClick={() => open(review, 'feedback')}>提出异议</Button>
        </>}
        {review.previous_revision_id && <Button onClick={() => void showHistory(review)}>查看更正记录</Button>}
      </Space>
    </Card>)}
    {result.total > 20 && <Pagination current={page} pageSize={20} total={result.total}
      showSizeChanger={false} onChange={setPage} />}
    <Modal open={!!selection} title={selection?.action === 'feedback' ? '提出考勤异议' : '确认周期考勤'}
      onCancel={() => { if (!busy) setSelection(undefined) }} onOk={() => void respond()} confirmLoading={busy}
      okText={selection?.action === 'feedback' ? '提交异议' : '确认考勤'} cancelText="返回"
      okButtonProps={{ disabled: selection?.action === 'feedback' && !comment.trim() }}>
      {selection && <PeriodReviewSummary review={selection.review} />}
      {selection?.action === 'feedback' && <Input.TextArea aria-label="异议说明"
        placeholder="请填写有异议的日期和情况" maxLength={500} rows={3} value={comment}
        onChange={event => setComment(event.target.value)} />}
      {requestError && <Alert style={{ marginTop: 12 }} type="error" message={requestError} />}
    </Modal>
    <Modal open={!!history} title="考勤摘要更正记录" onCancel={() => setHistory(undefined)} footer={null}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {history?.map(review => <Card key={review.revision_id} size="small"><PeriodReviewSummary review={review} /></Card>)}
      </Space>
    </Modal>
  </Space>
}
