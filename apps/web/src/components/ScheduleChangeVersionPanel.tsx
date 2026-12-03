import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from './AttendanceAccess'
import { ErrorState } from './States'

const base = '/v1/attendance/settings/schedule-change-versions'
type Action = 'enabled' | 'stopped'
type Event = { action: Action; reason: string; at: string; actor_id: number }
type Version = {
  id: number; name: string; version: number; start_date: string; end_date: string
  employee_ids: number[]; employee_choice_shift_ids?: number[]; state: string; event_id: number; history: Event[]; data_issue?: string | null
}
type FormValues = { source_id: number; employee_ids: number[]; start_date: string; end_date: string; employee_choice_shift_ids?: number[] }
type ShiftChoice = { id: number; code: string; name: string }
type Props = {
  employees: { id: number; name: string }[]
  sources: { id: number; name: string; approval_enabled: boolean; status: string }[]
  candidatesReady: boolean
}

function ScheduleChangeVersionPanelContent({ sources, employees, candidatesReady }: Props) {
  const { message } = App.useApp()
  const [rows, setRows] = useState<Version[]>([])
  const [listError, setListError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm<FormValues>()
  const sourceId = Form.useWatch('source_id', form)
  const [revision, setRevision] = useState(0)
  const [shifts, setShifts] = useState<ShiftChoice[]>([])
  const [shiftError, setShiftError] = useState('')
  const [shiftAttempt, retryShifts] = useState(0)
  const [checked, setChecked] = useState<{ id: number; digest: string } | null>(null)
  const [sourceError, setSourceError] = useState<string>()
  const [target, setTarget] = useState<{ row: Version; action: Action } | null>(null)
  const [reason, setReason] = useState('')
  const eligible = sources.filter(s => s.status === 'active' && s.approval_enabled)
  const canCreate = candidatesReady && employees.length > 0 && eligible.length > 0
  const load = async () => {
    try { setRows(await api.get<Version[]>(base)); setListError(null) }
    catch (error) { setRows([]); setListError(error) }
  }
  useEffect(() => { void load() }, [])
  useEffect(() => {
    if (!open) return
    let active = true
    setShiftError('')
    setShifts([])
    void api.get<ShiftChoice[]>(`${base}/employee-shift-options`).then(options => {
      if (active) setShifts(options)
    }).catch(error => {
      if (active) setShiftError(error instanceof Error ? error.message : '暂时无法读取备选班次。')
    })
    return () => { active = false }
  }, [open, shiftAttempt])
  useEffect(() => {
    let active = true
    setChecked(null)
    setSourceError(undefined)
    if (open && sourceId) {
      void api.get<{ digest: string }>(`${base}/sources/${sourceId}`).then(source => {
        if (active) setChecked({ id: sourceId, digest: source.digest })
      }).catch(error => {
        if (active) setSourceError(error instanceof Error ? error.message : '暂时无法读取这条排班规则。')
      })
    }
    return () => { active = false }
  }, [open, sourceId, revision])

  const save = async (values: FormValues) => {
    if (!checked || checked.id !== values.source_id || !canCreate || busy) return
    setBusy(true)
    try {
      await api.post(base, { ...values, expected_digest: checked.digest })
      setOpen(false)
      form.resetFields()
      await load()
      message.success('已保存排班审批方案，启用后生效。')
    } catch (error) {
      setChecked(null)
      setSourceError(error instanceof Error ? error.message : '保存失败，请重新核对规则。')
    } finally { setBusy(false) }
  }
  const changeState = async () => {
    if (!target || !reason.trim() || busy) return
    setBusy(true)
    try {
      await api.post(`${base}/${target.row.id}/action`, {
        expected_event_id: target.row.event_id, action: target.action, reason: reason.trim(),
      })
      setTarget(null)
      await load()
      message.success(target.action === 'enabled' ? '已启用排班审批。' : '已停止排班审批。')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '操作失败，请重新核对方案。')
      setTarget(null)
      await load()
    } finally { setBusy(false) }
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Alert type="info" showIcon message="排班变更审批"
      description="选择需要审批的员工和排班日期。方案启用后，修改这些排班要先提交申请，批准后才更新排班。" />
    {!!listError && <ErrorState error={listError} onRetry={() => void load()} />}
    {eligible.length === 0 && <span>请先在上方的合规规则中勾选“排班审批”并保存。</span>}
    <AttendanceWriteButton operation="companyScheduleApprovalManage" disabled={!canCreate || !!listError} onClick={() => setOpen(true)}>新增排班审批方案</AttendanceWriteButton>
    <Table<Version> size="small" rowKey="id" dataSource={rows} locale={{ emptyText: '还没有排班审批方案' }} columns={[
      { title: '方案', render: (_, row) => `${row.name} · 第${row.version}版` },
      { title: '适用员工', render: (_, row) => row.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '排班日期', render: (_, row) => `${row.start_date} 至 ${row.end_date}` },
      { title: '员工可选班次', render: (_, row) => row.employee_choice_shift_ids?.length
        ? `已指定 ${row.employee_choice_shift_ids.length} 个` : '未开放' },
      { title: '状态', render: (_, row) => <Space direction="vertical"><Tag>{row.data_issue ? '待核对' : row.state === 'enabled' ? '已启用' : row.state === 'stopped' ? '已停止' : '待启用'}</Tag>{row.data_issue}</Space> },
      { title: '操作', render: (_, row) => <AttendanceWriteButton operation="companyScheduleApprovalManage" disabled={!!row.data_issue} onClick={() => {
        setReason(''); setTarget({ row, action: row.state === 'enabled' ? 'stopped' : 'enabled' })
      }}>{row.state === 'enabled' ? '停止审批方案' : '启用审批方案'}</AttendanceWriteButton> },
    ]} expandable={{
      rowExpandable: row => row.history.length > 0,
      expandedRowRender: row => <Space direction="vertical">{row.history.map(event =>
        <span key={event.at}>{event.action === 'enabled' ? '启用' : '停止'} · {event.at} · 操作人编号 {event.actor_id} · {event.reason}</span>)}</Space>,
    }} />
    <AttendanceWriteModal operation="companyScheduleApprovalManage" title="新增排班审批方案" open={open}
      onCancel={() => { setOpen(false); form.resetFields() }} onOk={() => form.submit()} okText="保存方案" cancelText="取消"
      okButtonProps={{ disabled: !checked || checked.id !== sourceId || !canCreate }} confirmLoading={busy}>
      <Form form={form} layout="vertical" onFinish={save}>
        <Form.Item name="source_id" label="排班规则" rules={[{ required: true, message: '请选择排班规则' }]}>
          <Select options={eligible.map(s => ({ value: s.id, label: s.name }))} placeholder="请选择已勾选排班审批的规则" />
        </Form.Item>
        {sourceError && <Alert type="error" showIcon message={sourceError}
          action={<Button onClick={() => setRevision(value => value + 1)}>重新核对规则</Button>} />}
        <Form.Item name="employee_ids" label="适用员工" rules={[{ required: true, message: '请至少选择一名员工' }]}>
          <Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} />
        </Form.Item>
        <Form.Item name="employee_choice_shift_ids" label="员工可选班次"
          extra="填写后，借调员工可从这些班次中选一个提出调班申请。留空时由考勤管理员提交调班。">
          <Select mode="multiple" optionFilterProp="label" placeholder="选择允许员工申请的备选班次"
            options={shifts.map(shift => ({ value: shift.id, label: `${shift.name}（${shift.code}）` }))} />
        </Form.Item>
        {shiftError && <Alert type="warning" showIcon message={shiftError}
          action={<Button onClick={() => retryShifts(value => value + 1)}>重新读取班次</Button>} />}
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true, message: '请选择开始日期' }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" dependencies={['start_date']} rules={[
          { required: true, message: '请选择结束日期' },
          ({ getFieldValue }) => ({ validator: (_, end) => end && end < getFieldValue('start_date')
            ? Promise.reject(new Error('结束日期不能早于开始日期')) : Promise.resolve() }),
        ]}><Input type="date" /></Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="companyScheduleApprovalManage" title={target?.action === 'enabled' ? '启用排班审批方案' : '停止排班审批方案'}
      open={!!target} onCancel={() => setTarget(null)} onOk={() => void changeState()} confirmLoading={busy}
      okButtonProps={{ disabled: !reason.trim() }} okText="确认操作" cancelText="取消">
      <p>{target?.row.name} · {target?.row.start_date} 至 {target?.row.end_date}</p>
      <Input.TextArea aria-label="操作原因" placeholder="请填写操作原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export function ScheduleChangeVersionPanel(props: Props) {
  const access = useAttendanceAccess()
  return access.can('companyScheduleApprovalManage') ? <ScheduleChangeVersionPanelContent {...props} /> : null
}
