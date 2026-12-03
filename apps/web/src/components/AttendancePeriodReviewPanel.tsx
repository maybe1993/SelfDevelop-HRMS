import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Checkbox, Form, Input, Modal, Select, Space, Table } from 'antd'
import { periodReviewApi, type PeriodDecisionAction, type PeriodReview, type PublishPeriodReview } from '../api/attendance-period-reviews'
import { newRequestId } from '../utils/request-id'
import { useCurrentPage } from '../utils/use-current-page'
import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from './AttendanceAccess'
import { PeriodReviewSummary, periodReviewLabels } from './PeriodReviewSummary'

type Employee = { id: number; name: string }
type Draft = Omit<PublishPeriodReview, 'request_id' | 'expected_revision_id'>

export function AttendancePeriodReviewPanel({ employees }: { employees: Employee[] }) {
  const access = useAttendanceAccess()
  const [dueOnly, setDueOnly] = useState(false)
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [result, setResult] = useState({ total: 0, items: [] as PeriodReview[] })
  const [error, setError] = useState('')
  const [requestError, setRequestError] = useState('')
  const [busy, setBusy] = useState(false)
  const [publisher, setPublisher] = useState<{ old?: PeriodReview }>()
  const [decision, setDecision] = useState<PeriodReview>()
  const [history, setHistory] = useState<PeriodReview[]>()
  const [action, setAction] = useState<PeriodDecisionAction>('keep')
  const [reason, setReason] = useState('')
  const [form] = Form.useForm<Draft>()
  const attempt = useRef<{ payload: string; requestId: string }>()
  const { message } = App.useApp()
  const alive = useCurrentPage()

  useEffect(() => {
    let current = true
    setError('')
    setResult({ total: 0, items: [] })
    void periodReviewApi.list(dueOnly, page).then(data => { if (current) setResult(data) })
      .catch((cause: Error) => { if (current) setError(cause.message) })
    return () => { current = false }
  }, [dueOnly, page, refresh])

  function showPublisher(old?: PeriodReview) {
    form.resetFields()
    if (old) form.setFieldsValue({ employee_id: old.employee_id, start_date: old.start_date,
      end_date: old.end_date, deadline: old.deadline })
    attempt.current = undefined
    setRequestError('')
    setPublisher({ old })
  }

  async function publish() {
    if (!publisher || busy) return
    const values = await form.validateFields().catch(() => undefined)
    if (!values || !alive()) return
    setBusy(true)
    setRequestError('')
    const body = { ...values, reason: values.reason.trim(), expected_revision_id: publisher.old?.revision_id }
    const encoded = JSON.stringify(body)
    if (attempt.current?.payload !== encoded) attempt.current = { payload: encoded, requestId: newRequestId() }
    try {
      await periodReviewApi.publish({ ...body, request_id: attempt.current.requestId })
      if (!alive()) return
      setPublisher(undefined)
      setRefresh(value => value + 1)
      message.success('考勤摘要已发送')
    } catch (cause) {
      if (alive()) setRequestError(cause instanceof Error ? cause.message : '摘要未发送，请刷新后再试。')
    } finally {
      if (alive()) setBusy(false)
    }
  }

  function showDecision(review: PeriodReview) {
    setDecision(review)
    setAction('keep')
    setReason('')
    setRequestError('')
  }

  async function decide() {
    if (!decision || busy || !reason.trim() || (action === 'lock' && !access.can('companyWrite'))) return
    setBusy(true)
    setRequestError('')
    try {
      await periodReviewApi.decide(decision.id, { revision_id: decision.revision_id,
        response_id: decision.response?.id ?? null, action, reason: reason.trim() })
      if (!alive()) return
      setDecision(undefined)
      setRefresh(value => value + 1)
      message.success(action === 'lock' ? '期间已锁定' : '已记录办理决定')
    } catch (cause) {
      if (alive()) setRequestError(cause instanceof Error ? cause.message : '决定未保存，请刷新后再试。')
    } finally {
      if (alive()) setBusy(false)
    }
  }

  async function showHistory(review: PeriodReview) {
    try {
      const items = await periodReviewApi.history(review.id, false)
      if (alive()) setHistory(items)
    } catch (cause) {
      if (alive()) message.error(cause instanceof Error ? cause.message : '暂时无法读取处理记录。')
    }
  }

  return <Card title="员工周期确认" style={{ marginBottom: 16 }}>
    <Space wrap style={{ marginBottom: 12 }}>
      <AttendanceWriteButton type="primary" onClick={() => showPublisher()}>发送周期摘要</AttendanceWriteButton>
      <Checkbox checked={dueOnly} onChange={event => { setPage(1); setDueOnly(event.target.checked) }}>只看到期未确认及异议</Checkbox>
      <Button onClick={() => setRefresh(value => value + 1)}>刷新</Button>
    </Space>
    {error && <Alert type="error" showIcon message={error} />}
    <Table rowKey="id" size="small" dataSource={result.items} scroll={{ x: 700 }}
      pagination={{ current: page, pageSize: 30, total: result.total, showSizeChanger: false, onChange: setPage }}
      columns={[
        { title: '员工', dataIndex: 'employee_name' },
        { title: '考勤期间', render: (_, row) => `${row.start_date} 至 ${row.end_date}` },
        { title: '回复截止', dataIndex: 'deadline' },
        { title: '状态', render: (_, row) => periodReviewLabels[row.state] },
        { title: '操作', render: (_, row) => <Space wrap>
          <Button size="small" onClick={() => void showHistory(row)}>查看记录</Button>
          {row.can_decide && <AttendanceWriteButton size="small" onClick={() => showDecision(row)}>办理</AttendanceWriteButton>}
          {row.state !== 'locked' && <AttendanceWriteButton size="small" onClick={() => showPublisher(row)}>更正并重发</AttendanceWriteButton>}
        </Space> },
      ]} />
    <AttendanceWriteModal open={!!publisher} title={publisher?.old ? '更正并重发摘要' : '发送周期考勤摘要'}
      onCancel={() => { if (!busy) setPublisher(undefined) }} onOk={() => void publish()} confirmLoading={busy}
      okText="发送摘要" cancelText="返回">
      <Form form={form} layout="vertical">
        <Form.Item name="employee_id" label="员工" rules={[{ required: true }]}>
          <Select disabled={!!publisher?.old} showSearch optionFilterProp="label"
            options={employees.map(employee => ({ value: employee.id, label: employee.name }))} />
        </Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}>
          <Input type="date" readOnly={!!publisher?.old} />
        </Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}>
          <Input type="date" readOnly={!!publisher?.old} />
        </Form.Item>
        <Form.Item name="deadline" label="回复截止日期" rules={[{ required: true }]}>
          <Input type="date" />
        </Form.Item>
        <Form.Item name="reason" label="发送原因" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea maxLength={300} rows={2} />
        </Form.Item>
      </Form>
      {requestError && <Alert type="error" message={requestError} />}
    </AttendanceWriteModal>
    <AttendanceWriteModal open={!!decision} title="办理周期考勤确认" onOk={() => void decide()}
      onCancel={() => { if (!busy) setDecision(undefined) }} confirmLoading={busy} okText="保存决定" cancelText="返回"
      okButtonProps={{ disabled: !reason.trim() }}>
      {decision && <PeriodReviewSummary review={decision} />}
      <Form layout="vertical" style={{ marginTop: 12 }}>
        <Form.Item label="办理决定">
          <Select aria-label="办理决定" value={action} onChange={setAction} options={[
            { value: 'keep', label: '保留现状' },
            ...(access.can('companyWrite') ? [{ value: 'lock' as const, label: '锁定本期考勤' }] : []),
          ]} />
        </Form.Item>
        <Form.Item label="办理原因" required>
          <Input.TextArea aria-label="办理原因" maxLength={300} rows={2} value={reason}
            onChange={event => setReason(event.target.value)} />
        </Form.Item>
      </Form>
      {requestError && <Alert type="error" message={requestError} />}
    </AttendanceWriteModal>
    <Modal open={!!history} title="周期考勤办理记录" onCancel={() => setHistory(undefined)} footer={null}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {history?.map(row => <Card key={row.revision_id} size="small">
          <PeriodReviewSummary review={row} />
          <div>发送原因　{row.publication_reason}</div>
        </Card>)}
      </Space>
    </Modal>
  </Card>
}
