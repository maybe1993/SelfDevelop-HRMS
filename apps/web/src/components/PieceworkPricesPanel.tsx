import { useCallback, useEffect, useState } from 'react'
import { Alert, App, Button, DatePicker, Form, Input, Select, Space, Table } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { ApiError } from '../api/client'
import {
  PIECEWORK_DECIMAL, PIECEWORK_PRICE_MANAGE, PRICE_SCOPE_LABEL, pieceworkApi,
  pieceworkInputError, type PieceworkPriceRecord, type PieceworkPriceScope, type PriceDepartment,
} from '../api/piecework'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState, PageHeader } from './States'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { useCurrentPage } from '../utils/use-current-page'

interface PriceFields {
  project: string
  unit: string
  effective_period: Dayjs
  scope: PieceworkPriceScope
  department_id?: number
  employee_id?: number
  unit_price: string
  reason: string
}

export default function PieceworkPricesPanel() {
  const [filters, setFilters] = useState({ project: '', unit: '' })
  const [page, setPage] = useState(1)
  const [revision, setRevision] = useState(0)
  const [items, setItems] = useState<PieceworkPriceRecord[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState<unknown>(null)
  const [options, setOptions] = useState<{ departments: PriceDepartment[]; staff: StaffOption[]; company: boolean }>()
  const [optionsError, setOptionsError] = useState<unknown>(null)
  const [draft, setDraft] = useState<PieceworkPriceRecord | null>()
  const isCurrent = useCurrentPage()

  useEffect(() => {
    let current = true
    setLoading(true); setListError(null)
    void pieceworkApi.prices(filters.project, filters.unit, page).then(result => {
      if (current) { setItems(result.items); setTotal(result.total) }
    }, error => { if (current) setListError(error) }).finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [filters, page, revision])

  const loadOptions = useCallback(async () => {
    setOptionsError(null)
    try {
      const [departments, staff] = await Promise.all([pieceworkApi.priceDepartments(), loadStaffOptions('piecework')])
      if (isCurrent()) setOptions({ departments: departments.items, staff, company: departments.can_manage_company })
    } catch (error) {
      if (isCurrent()) setOptionsError(error)
    }
  }, [isCurrent])
  useEffect(() => { void loadOptions() }, [loadOptions])

  const scopeText = (row: PieceworkPriceRecord) => {
    if (row.scope === 'employee') {
      const person = options?.staff.find(p => p.id === row.employee_id)
      return person ? `个人 · ${person.name}（${person.employee_no}）` : `个人 · 员工 #${row.employee_id}`
    }
    if (row.scope === 'department') return `部门 · ${options?.departments.find(d => d.id === row.department_id)?.name ?? `#${row.department_id}`}`
    return '公司'
  }

  return <Space direction="vertical" size={16} style={{ width: '100%' }}>
    <PageHeader title="计件单价" description="录入时依次采用个人、实际工作部门、公司单价。单价按自然月生效，取该范围内截至生产月份的最新单价。" />
    <Form layout="inline" onFinish={({ project, unit }) => {
      setFilters({ project: project?.trim() ?? '', unit: unit?.trim() ?? '' }); setPage(1)
    }}>
      <Form.Item label="计件项目" name="project"><Input maxLength={100} /></Form.Item>
      <Form.Item label="单位" name="unit"><Input maxLength={20} /></Form.Item>
      <Space>
        <Button htmlType="submit">查找单价</Button>
        <Button onClick={() => setRevision(v => v+1)}>刷新单价</Button>
        <RoleButton permission={PIECEWORK_PRICE_MANAGE} type="primary" disabled={!options} onClick={() => setDraft(null)}>新增单价</RoleButton>
      </Space>
    </Form>
    {!!optionsError && <ErrorState error={optionsError} onRetry={loadOptions} />}
    {!!listError ? <ErrorState error={listError} onRetry={() => setRevision(v => v+1)} /> :
      <Table rowKey="id" size="small" loading={loading} dataSource={items} scroll={{ x: 750 }}
        pagination={{ current: page, pageSize: 50, total, onChange: setPage, showSizeChanger: false }}
        columns={[
          { title: '计件项目', dataIndex: 'project' },
          { title: '单位', dataIndex: 'unit' },
          { title: '适用范围', render: (_, row) => scopeText(row) },
          { title: '生效月份', dataIndex: 'effective_period' },
          { title: '单价（元）', dataIndex: 'unit_price' },
          { title: '定价说明', dataIndex: 'reason' },
          { title: '操作', render: (_, row) => <RoleButton permission={PIECEWORK_PRICE_MANAGE} disabled={!options}
            onClick={() => setDraft(row)}>更正单价</RoleButton> },
        ]} />}
    {draft !== undefined && options && <PriceEditor saved={draft} options={options} onClose={() => setDraft(undefined)}
      onRefresh={() => { setDraft(undefined); setRevision(v => v+1) }}
      onSaved={() => { setDraft(undefined); setPage(1); setRevision(v => v+1) }} />}
  </Space>
}

function PriceEditor({ saved, options, onClose, onRefresh, onSaved }: {
  saved: PieceworkPriceRecord | null
  options: { departments: PriceDepartment[]; staff: StaffOption[]; company: boolean }
  onClose: () => void
  onRefresh: () => void
  onSaved: () => void
}) {
  const [form] = Form.useForm<PriceFields>()
  const scope = Form.useWatch('scope', form)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const isCurrent = useCurrentPage()
  const access = useRoleAccess()
  const { message } = App.useApp()
  const defaultScope = options.company ? 'company' : options.departments.length ? 'department' : 'employee'

  async function save() {
    let formValues: PriceFields
    try { formValues = await form.validateFields() } catch { return }
    if (!isCurrent() || !access.can(PIECEWORK_PRICE_MANAGE) || saving) return
    const { scope, project, unit, effective_period, department_id, employee_id, unit_price, reason } = formValues
    if ((scope === 'department' && !department_id) || (scope === 'employee' && !employee_id) || (scope === 'company' && !options.company)) {
      setError(pieceworkInputError('请先选定有权维护的计件单价范围。'))
      return
    }
    setSaving(true); setError(null)
    try {
      await pieceworkApi.savePrice({
        project: project.trim(), unit: unit.trim(), effective_period: effective_period.format('YYYY-MM'),
        department_id: scope === 'department' ? department_id ?? null : null,
        employee_id: scope === 'employee' ? employee_id ?? null : null,
        unit_price, reason: reason.trim(), expected_price_id: saved?.id ?? null,
      })
      if (isCurrent()) { message.success('计件单价已保存'); onSaved() }
    } catch (err) {
      if (isCurrent()) setError(err)
    } finally {
      if (isCurrent()) setSaving(false)
    }
  }

  return <RoleModal open permission={PIECEWORK_PRICE_MANAGE} title={saved ? '更正计件单价' : '新增计件单价'}
    okText="保存单价" onOk={() => void save()} confirmLoading={saving}
    onCancel={onClose} closable={!saving} maskClosable={!saving} cancelButtonProps={{ disabled: saving }}>
    {!!error && <Space direction="vertical" style={{ width: '100%', marginBottom: 12 }}>
      <ErrorState error={error} />
      {error instanceof ApiError && error.status === 409 && <Button onClick={onRefresh}>关闭并刷新单价</Button>}
    </Space>}
    {saved && <Alert type="info" message="更正会追加本月单价记录。已经审核的历史明细保留当时所用的单价。" />}
    <Form name="piecework-price-editor" form={form} layout="vertical" disabled={saving} initialValues={{
      ...saved, scope: saved?.scope ?? defaultScope, unit: saved?.unit ?? '件',
      effective_period: saved ? dayjs(saved.effective_period + '-01') : dayjs(), reason: '',
    }}>
      <Form.Item name="project" label="计件项目" rules={[{ required: true, whitespace: true, message: '请填写计件项目' }]}>
        <Input aria-label="计件项目" maxLength={100} disabled={!!saved || saving} />
      </Form.Item>
      <Form.Item name="unit" label="单位" rules={[{ required: true, whitespace: true, message: '请填写单位' }]}>
        <Input maxLength={20} disabled={!!saved || saving} />
      </Form.Item>
      <Form.Item name="effective_period" label="生效月份" rules={[{ required: true, message: '请选择生效月份' }]}>
        <DatePicker picker="month" disabled={!!saved || saving} />
      </Form.Item>
      <Form.Item name="scope" label="适用范围" rules={[{ required: true, message: '请选择适用范围' }]}>
        <Select disabled={!!saved || saving} options={[
          ...(options.company ? [{ value: 'company', label: PRICE_SCOPE_LABEL.company }] : []),
          { value: 'department', label: PRICE_SCOPE_LABEL.department }, { value: 'employee', label: PRICE_SCOPE_LABEL.employee },
        ]} />
      </Form.Item>
      {scope === 'department' && <Form.Item name="department_id" label="部门" preserve={false}
        rules={[{ required: true, message: '请选择部门' }]}>
        <Select showSearch optionFilterProp="label" disabled={!!saved || saving}
          options={options.departments.map(d => ({ value: d.id, label: d.name }))} />
      </Form.Item>}
      {scope === 'employee' && <Form.Item name="employee_id" label="员工" preserve={false}
        rules={[{ required: true, message: '请选择员工' }]}>
        <Select showSearch optionFilterProp="label" disabled={!!saved || saving}
          options={options.staff.map(p => ({ value: p.id, label: `${p.name}（${p.employee_no}）` }))} />
      </Form.Item>}
      <Form.Item name="unit_price" label="单价（元）" rules={[{ required: true, pattern: PIECEWORK_DECIMAL, message: '请填写非负单价，最多4位小数' }]}>
        <Input aria-label="单价（元）" inputMode="decimal" />
      </Form.Item>
      <Form.Item name="reason" label="定价说明" rules={[{ required: true, whitespace: true, message: '请填写定价说明' }]}>
        <Input.TextArea aria-label="定价说明" maxLength={500} />
      </Form.Item>
    </Form>
  </RoleModal>
}
