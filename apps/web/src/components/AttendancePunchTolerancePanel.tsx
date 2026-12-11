import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Form, Input, InputNumber, Select, Space, Table, Tag, Typography } from 'antd'
import { ApiError, api } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'
import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from './AttendanceAccess'
import { ErrorState } from './States'

const base = '/v1/attendance/settings/punch-tolerances'
const statuses = { draft: '草稿', active: '已启用', inactive: '已停用' }
const actions = { activate: '启用规则', deactivate: '停用规则' }

interface Draft {
  name: string
  employee_ids: number[]
  start_date: string
  end_date: string
  late_tolerance: number
  early_tolerance: number
}

interface Rule extends Draft {
  id: number
  status: keyof typeof statuses
}

interface PanelProps {
  employees: { id: number; name: string }[]
  candidatesReady: boolean
  refreshAttempt: number
}

function dateStamp(value?: string) {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return NaN
  const date = new Date(`${value}T00:00:00Z`)
  const stamp = date.getTime()
  return Number.isFinite(stamp) && date.toISOString().slice(0, 10) === value ? stamp : NaN
}

function isRule(rule: Rule | null | undefined): rule is Rule {
  return !!rule && Number.isSafeInteger(rule.id) && rule.id > 0
    && typeof rule.name === 'string' && Array.isArray(rule.employee_ids) && rule.employee_ids.length > 0
    && typeof rule.start_date === 'string' && typeof rule.end_date === 'string'
    && Number.isInteger(rule.late_tolerance) && Number.isInteger(rule.early_tolerance)
    && Object.hasOwn(statuses, rule.status)
}

const minutesRules = [
  { required: true, message: '请填写宽限分钟数。' },
  { type: 'integer' as const, min: 0, max: 1440, message: '请输入 0 至 1440 之间的整数。' },
]

export function AttendancePunchTolerancePanel({ employees, candidatesReady, refreshAttempt }: PanelProps) {
  const isCurrentPage = useCurrentPage()
  const access = useAttendanceAccess()
  const { message } = App.useApp()
  const [rows, setRows] = useState<Rule[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [editing, setEditing] = useState(false)
  const [operation, setOperation] = useState<{ row: Rule; action: keyof typeof actions } | null>(null)
  const [busy, setBusy] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [draftForm] = Form.useForm<Draft>()
  const [actionForm] = Form.useForm<{ reason: string }>()
  const loadSequence = useRef(0)
  const writing = useRef(false)

  const load = useCallback(async () => {
    const sequence = ++loadSequence.current
    setLoading(true)
    setLoadError(null)
    try {
      const rules = await api.get<Rule[]>(base)
      if (!Array.isArray(rules) || !rules.every(isRule)) throw new Error('invalid rule list')
      if (sequence === loadSequence.current) setRows(rules)
    } catch (error) {
      if (sequence === loadSequence.current) setLoadError(error)
    } finally {
      if (sequence === loadSequence.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
    return () => { loadSequence.current += 1 }
  }, [load, refreshAttempt])

  const employeeNames = new Map(employees.map(employee => [employee.id, employee.name]))
  const names = (ids: number[]) => ids.map(id => employeeNames.get(id) ?? `员工编号${id}`).join('、')
  const ready = !loading && !loadError

  async function save(path: string, body: Draft | { reason: string }, status: Rule['status'], id?: number) {
    if (!isCurrentPage() || !ready || writing.current) return
    writing.current = true
    setBusy(true)
    setSaveError('')
    try {
      const rule = await api.post<Rule>(path, body)
      if (!isCurrentPage()) return
      if (!isRule(rule) || (id !== undefined && rule.id !== id) || rule.status !== status) {
        setSaveError('暂时无法确认操作结果。请先刷新规则列表并核对记录。')
        return
      }
      setRows(current => id === undefined
        ? [rule, ...current.filter(row => row.id !== rule.id)]
        : current.map(row => row.id === id ? rule : row))
      if (status === 'draft') {
        draftForm.resetFields()
        setEditing(false)
        message.success('草稿已保存，可以另行启用。')
      } else {
        actionForm.resetFields()
        setOperation(null)
        message.success(status === 'active' ? '宽限规则已启用。' : '宽限规则已停用。')
      }
    } catch (error) {
      if (isCurrentPage()) setSaveError(error instanceof ApiError ? error.message : '操作失败，请稍后重试。')
    } finally {
      writing.current = false
      if (isCurrentPage()) setBusy(false)
    }
  }

  async function saveDraft() {
    const draft = await draftForm.validateFields().catch(() => null)
    if (draft && candidatesReady && access.can('write')) {
      await save(base, { ...draft, name: draft.name.trim() }, 'draft')
    }
  }

  async function saveOperation() {
    const values = await actionForm.validateFields().catch(() => null)
    if (values && operation && access.can('calculate')) {
      const { row, action } = operation
      await save(`${base}/${row.id}/${action}`, { reason: values.reason.trim() }, action === 'activate' ? 'active' : 'inactive', row.id)
    }
  }

  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Alert showIcon type="info"
      message="宽限只决定是否标记异常，日报仍记录实际分钟。"
      description="例如宽限 5 分钟，迟到 5 分钟仍记 5 分钟，但不标异常。迟到 8 分钟则标记异常，仍记 8 分钟。早退按同样方式处理。保存草稿后需另行启用，已有日报由考勤管理员重算后更新。" />
    <AttendanceWriteButton type="primary" disabled={!ready || !candidatesReady || busy}
      onClick={() => { setSaveError(''); setEditing(true) }}>新建宽限规则</AttendanceWriteButton>
    {loadError ? <ErrorState error={loadError} title="宽限规则加载失败" onRetry={load} /> :
      <Table<Rule> rowKey="id" size="small" loading={loading} dataSource={rows} scroll={{ x: 820 }}
        locale={{ emptyText: '暂无迟到早退宽限规则' }} columns={[
          { title: '规则名称', dataIndex: 'name' },
          { title: '适用员工', render: (_, row) => names(row.employee_ids) },
          { title: '适用排班日期', render: (_, row) => `${row.start_date} 至 ${row.end_date}` },
          { title: '迟到宽限', render: (_, row) => `${row.late_tolerance} 分钟` },
          { title: '早退宽限', render: (_, row) => `${row.early_tolerance} 分钟` },
          { title: '状态', render: (_, row) => <Tag color={row.status === 'active' ? 'green' : undefined}>{statuses[row.status]}</Tag> },
          ...(access.can('calculate') ? [{ title: '操作', render: (_: unknown, row: Rule) => {
            if (row.status === 'inactive') return null
            const action = row.status === 'draft' ? 'activate' : 'deactivate'
            return <AttendanceWriteButton operation="calculate" disabled={!ready || busy}
              onClick={() => { actionForm.resetFields(); setSaveError(''); setOperation({ row, action }) }}>{actions[action]}</AttendanceWriteButton>
          } }] : []),
        ]} />}
    <AttendanceWriteModal title="新建宽限规则" open={editing} onOk={() => void saveDraft()}
      onCancel={() => { if (!busy) setEditing(false) }} cancelText="关闭" okText="保存草稿" confirmLoading={busy}
      okButtonProps={{ disabled: !ready || !candidatesReady }}>
      {saveError && editing && <Alert type="error" showIcon message={saveError} style={{ marginBottom: 16 }} />}
      <Form form={draftForm} name="punch-tolerance-draft" layout="vertical" disabled={busy}
        initialValues={{ late_tolerance: 0, early_tolerance: 0 }}>
        <Form.Item name="name" label="规则名称" rules={[{ required: true, whitespace: true, message: '请填写规则名称。' }]}>
          <Input maxLength={64} />
        </Form.Item>
        <Form.Item name="employee_ids" label="适用员工" rules={[{ required: true, type: 'array', min: 1, message: '请至少选择一名员工。' }, {
          validator: async (_, ids?: number[]) => {
            if (ids?.some(id => !employeeNames.has(id))) throw new Error('员工名单已变化，请重新选择。')
          },
        }]}>
          <Select mode="multiple" optionFilterProp="label" disabled={!candidatesReady || busy}
            options={employees.map(employee => ({ value: employee.id, label: employee.name }))} />
        </Form.Item>
        <Form.Item name="start_date" label="排班开始日期" rules={[{ required: true, message: '请选择开始日期。' }, {
          validator: async (_, value?: string) => {
            if (value && !Number.isFinite(dateStamp(value))) throw new Error('请选择有效的开始日期。')
          },
        }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="排班结束日期" extra="起止日期都计入，最多 366 天。" dependencies={['start_date']}
          rules={[{ required: true, message: '请选择结束日期。' }, ({ getFieldValue }) => ({
            validator: async (_, value?: string) => {
              if (!value) return
              const end = dateStamp(value)
              if (!Number.isFinite(end)) throw new Error('请选择有效的结束日期。')
              const start = dateStamp(getFieldValue('start_date'))
              if (end < start) throw new Error('结束日期不能早于开始日期。')
              if ((end - start) / 86_400_000 >= 366) throw new Error('适用排班日期最多 366 天。')
            },
          })]}><Input type="date" /></Form.Item>
        <Form.Item name="late_tolerance" label="迟到宽限（分钟）" rules={minutesRules}>
          <InputNumber controls={false} style={{ width: '100%' }} />
        </Form.Item>
        <Form.Item name="early_tolerance" label="早退宽限（分钟）" rules={minutesRules}>
          <InputNumber controls={false} style={{ width: '100%' }} />
        </Form.Item>
      </Form>
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="calculate" title={operation && actions[operation.action]} open={operation !== null}
      onOk={() => void saveOperation()} onCancel={() => { if (!busy) setOperation(null) }}
      cancelText="关闭" okText={operation?.action === 'deactivate' ? '确认停用' : '确认启用'} confirmLoading={busy}
      okButtonProps={{ disabled: !ready }}>
      {operation && <Typography.Paragraph>
        {operation.row.name}，{names(operation.row.employee_ids)}，{operation.row.start_date} 至 {operation.row.end_date}
      </Typography.Paragraph>}
      {saveError && operation && <Alert type="error" showIcon message={saveError} style={{ marginBottom: 16 }} />}
      <Form form={actionForm} name="punch-tolerance-action" layout="vertical" disabled={busy}>
        <Form.Item name="reason" label="操作原因" rules={[{ required: true, whitespace: true, message: '请填写操作原因。' }]}>
          <Input.TextArea maxLength={300} />
        </Form.Item>
      </Form>
    </AttendanceWriteModal>
  </Space>
}
