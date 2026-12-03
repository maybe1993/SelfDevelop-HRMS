import { useRef, useState } from 'react'
import { Alert, Form, Input, Modal, Select, App } from 'antd'
import { scheduleApi, type ScheduleItem, type ShiftOption } from '../api/schedule'
import { newRequestId } from '../utils/request-id'
import { useCurrentPage } from '../utils/use-current-page'

type Props = {
  row: ScheduleItem
  employeeName: string
  shifts: ShiftOption[]
  request?: typeof scheduleApi.requestChange
  onClose: () => void
  onSaved: () => void
}

export function ScheduleChangeRequest({ row, employeeName, shifts, request = scheduleApi.requestChange, onClose, onSaved }: Props) {
  const [form] = Form.useForm<{ new_shift_id: number; reason: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submitting = useRef(false)
  const attempt = useRef<{ body: string; id: string }>()
  const active = useCurrentPage()
  const { message } = App.useApp()

  async function submit() {
    if (submitting.current) return
    submitting.current = true
    setBusy(true)
    setError('')
    try {
      const values = await form.validateFields()
      if (!active()) return
      const body = {
        employee_id: row.employee_id, work_date: row.work_date,
        expected_shift_id: row.shift_id, new_shift_id: values.new_shift_id, reason: values.reason.trim(),
      }
      const signature = JSON.stringify(body)
      if (attempt.current?.body !== signature) attempt.current = { body: signature, id: newRequestId() }
      const result = await request({ ...body, request_id: attempt.current.id })
      if (active()) { message.success(result.message); onSaved() }
    } catch (cause) {
      if (active() && !(cause && typeof cause === 'object' && 'errorFields' in cause)) {
        setError(cause instanceof Error ? cause.message : '申请未能提交，请稍后重试。')
      }
    } finally {
      submitting.current = false
      if (active()) setBusy(false)
    }
  }

  return <Modal open title="申请调班" onCancel={onClose} onOk={() => void submit()}
    okText="提交审批" cancelText="取消" confirmLoading={busy} closable={!busy}
    maskClosable={!busy} keyboard={!busy} cancelButtonProps={{ disabled: busy }}>
    <p>{employeeName} · {row.work_date} · 原班次为{row.shift_name ?? row.shift_code ?? '待核对'}</p>
    <p>审批期间仍按原班出勤。批准后才换班，驳回后继续按原班出勤。</p>
    {error && <Alert type="error" showIcon message={error} />}
    <Form form={form} layout="vertical">
      <Form.Item name="new_shift_id" label="申请班次" rules={[{ required: true, message: '请选择要换到的班次' }]}>
        <Select showSearch optionFilterProp="label" options={shifts.filter(shift => shift.id !== row.shift_id)
          .map(shift => ({ value: shift.id, label: shift.name + '（' + shift.code + '）' }))} />
      </Form.Item>
      <Form.Item name="reason" label="调班原因" rules={[{ required: true, whitespace: true, message: '请填写调班原因' }]}>
        <Input.TextArea rows={3} maxLength={300} />
      </Form.Item>
    </Form>
  </Modal>
}
