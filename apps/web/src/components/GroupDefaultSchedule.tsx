import { Alert, App, Button, DatePicker, Form, Modal, Select, Space, Table, Tag } from 'antd'
import type { Dayjs } from 'dayjs'
import { useEffect, useRef, useState } from 'react'
import { scheduleApi, type EmployeeLite, type GroupSchedulePreview, type GroupScheduleSelection } from '../api/schedule'

type PreviewRow = GroupSchedulePreview['rows'][number]

function dateStatus(row: PreviewRow) {
  const groups = [
    { label: '已有排班', dates: row.statuses.filter(day => day.scheduled).map(day => day.date) },
    { label: '已锁定', dates: row.statuses.filter(day => day.locked).map(day => day.date) },
    { label: '调班待审批', dates: row.statuses.filter(day => day.pending_approval).map(day => day.date) },
    { label: '改班需审批', dates: row.statuses.filter(day => day.approval_required && !day.pending_approval).map(day => day.date) },
    { label: '非工作期间', dates: row.statuses.filter(day => day.outside_employment).map(day => day.date) },
  ]
  const active = groups.filter(group => group.dates.length)
  return active.length ? <Space direction="vertical" size={4}>{active.map(group => (
    <details key={group.label}><summary>{group.label} {group.dates.length} 天</summary>{group.dates.join('、')}</details>
  ))}</Space> : '无'
}

export function GroupDefaultSchedule({ employees, onClose, onSaved }: {
  employees: EmployeeLite[]
  onClose: () => void
  onSaved: () => void
}) {
  const [form] = Form.useForm<{ employee_ids: number[]; dates: [Dayjs, Dayjs] }>()
  const [preview, setPreview] = useState<{ input: GroupScheduleSelection; result: GroupSchedulePreview } | null>(null)
  const [busy, setBusy] = useState<'preview' | 'save' | null>(null)
  const [error, setError] = useState('')
  const sequence = useRef(0)
  const mounted = useRef(false)
  const { message } = App.useApp()
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])

  const loadPreview = async () => {
    let values
    try { values = await form.validateFields() } catch { return }
    const revision = ++sequence.current
    const input = {
      employee_ids: values.employee_ids,
      start_date: values.dates[0].format('YYYY-MM-DD'),
      end_date: values.dates[1].format('YYYY-MM-DD'),
    }
    setPreview(null)
    setError('')
    setBusy('preview')
    try {
      const result = await scheduleApi.previewGroupDefaults(input)
      if (mounted.current && revision === sequence.current) setPreview({ input, result })
    } catch (err) {
      if (mounted.current && revision === sequence.current) setError(err instanceof Error ? err.message : '未能读取分组，请稍后再试')
    } finally {
      if (mounted.current) setBusy(null)
    }
  }

  const confirm = async () => {
    if (busy || !preview?.result.can_confirm) return
    setError('')
    setBusy('save')
    try {
      const result = await scheduleApi.confirmGroupDefaults(preview.input, preview.result.digest)
      if (!mounted.current) return
      message.success(result.message)
      onSaved()
    } catch (err) {
      if (!mounted.current) return
      setPreview(null)
      setError(err instanceof Error ? err.message : '未能保存，请重新核对')
    } finally {
      if (mounted.current) setBusy(null)
    }
  }

  return <Modal title="按分组补排" width={860} open onCancel={onClose} closable={busy !== 'save'} maskClosable={false}
    footer={[
      <Button key="cancel" onClick={onClose} disabled={busy === 'save'}>返回</Button>,
      <Button key="preview" onClick={() => void loadPreview()} loading={busy === 'preview'} disabled={busy === 'save'}>核对分组和日期</Button>,
      <Button key="save" type="primary" disabled={!!busy || !preview?.result.can_confirm} loading={busy === 'save'}
        onClick={() => void confirm()}>确认补排</Button>,
    ]}>
    <Form form={form} layout="vertical" disabled={busy === 'save'} onValuesChange={() => {
      sequence.current++; setPreview(null); setError('')
    }}>
      <Form.Item name="employee_ids" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
        <Select mode="multiple" showSearch optionFilterProp="label" placeholder="请选择需要补排的员工"
          options={employees.map(employee => ({ value: employee.id, label: `${employee.employee_no} ${employee.name}` }))} />
      </Form.Item>
      <Form.Item name="dates" label="补排日期" rules={[{ required: true, message: '请选择日期区间' }]}>
        <DatePicker.RangePicker style={{ width: '100%' }} />
      </Form.Item>
    </Form>
    {error && <Alert type="error" showIcon message={error} />}
    {preview && <>
      <Alert showIcon type={preview.result.can_confirm ? 'info' : 'warning'} style={{ marginBottom: 12 }}
        message={preview.result.can_confirm ? `核对后可补排 ${preview.result.count} 条班次` : '请核对下方提示或调整员工和日期'}
        description="使用员工当前适用分组的默认班次。所选日期逐日检查，原排班和受保护日期保留。" />
      <Table size="small" rowKey="employee_id" dataSource={preview.result.rows} pagination={{ pageSize: 10 }}
        columns={[
          { title: '员工', dataIndex: 'employee_name' },
          { title: '分组和班次', render: (_, row: PreviewRow) => row.group_name && <>
            {row.group_name}{row.shift_name && <div>{row.shift_name}</div>}
          </> },
          { title: '本次补排日期', render: (_, row: PreviewRow) => row.issue ? <Tag color="orange">待核对</Tag> : row.dates.length ?
            <details><summary>{row.dates.length} 天</summary>{row.dates.join('、')}</details> : '无' },
          { title: '保留的日期', render: (_, row: PreviewRow) => dateStatus(row) },
          { title: '待处理', render: (_, row: PreviewRow) => row.issue ?? '无' },
        ]} />
    </>}
  </Modal>
}
