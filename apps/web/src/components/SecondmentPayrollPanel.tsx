import { useEffect, useState } from 'react'
import { Alert, Button, Card, Empty, Input, Modal, Select, Space, Spin, Table, Typography } from 'antd'
import { api } from '../api/client'

type Department = { id: number; name: string }
type Secondment = { id: number; employee_name: string; employee_no: string }
type Task = { id: number; scheme_name: string }
type Line = { item_code: string; item_name: string; item_type: string; amount: string }
type WageSegment = { department_id: number; start_date: string; end_date: string; items: Line[] }
type DepartmentWage = { status: string; review_pending: boolean; segments: WageSegment[]; review_detail_id?: number }
type Review = { status: string; token: string; source_current: boolean; editable_items: string[]; segments: WageSegment[];
  unassigned: Line[]; personal_items: Line[]; statement: {gross_pay: string; tax: string; net_pay: string} }

const labels: Record<string, string> = { income: '收入', deduction: '扣款', statistical: '统计', tax: '个税' }
function amountText(value: string) {
  const [whole, fractional = ''] = value.split('.')
  return `${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${fractional.replace(/0+$/, '').padEnd(2, '0')}`
}
const segmentKey = (segment: WageSegment) => `${segment.department_id}:${segment.start_date}`
const errorText = (err: unknown, fallback: string) => err instanceof Error ? err.message : fallback

function useSecondmentData<T>(path: string | undefined, fallback: string) {
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>()
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!path) return
    let active = true
    void api.get<T>(path).then(data => {
      if (active) setResult({ path, data })
    }).catch(err => {
      if (active) setResult({ path, error: errorText(err, fallback) })
    })
    return () => { active = false }
  }, [path, fallback, attempt])
  const current = result?.path === path ? result : undefined
  return { ...current, loading: path !== undefined && !current, refresh: () => {
    setResult(undefined)
    setAttempt(value => value + 1)
  } }
}

function Segments({ segments, departments }: { segments: WageSegment[]; departments: Department[] }) {
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    {segments.map(segment => <Card key={segmentKey(segment)} size="small" title={<Space wrap>
      <span>{departments.find(department => department.id === segment.department_id)?.name ?? '所属部门'}</span>
      <Typography.Text type="secondary">{segment.start_date} 至 {segment.end_date}</Typography.Text>
    </Space>}>
      <LineTable lines={segment.items} empty="这个时间段还没有可列明的薪资项。" />
    </Card>)}
  </Space>
}

function LineTable({ lines, empty }: { lines: Line[]; empty: string }) {
  return <Table rowKey="item_code" size="small" pagination={false} dataSource={lines} locale={{ emptyText: empty }} columns={[
    { title: '薪资项', dataIndex: 'item_name' },
    { title: '类别', dataIndex: 'item_type', render: (kind: string) => labels[kind] ?? '待核对' },
    { title: '金额', dataIndex: 'amount', align: 'right', render: amountText },
  ]} />
}

function AllocationEditor({ detailId, review, departments, onSaved }: {
  detailId: number; review: Review; departments: Department[]; onSaved: (review: Review) => void
}) {
  const lines = new Map([...review.unassigned, ...review.segments.flatMap(segment => segment.items)]
    .map(item => [item.item_code, item]))
  const options = review.editable_items.map(code => ({ value: code, label: lines.get(code)?.item_name ?? code }))
  const [code, setCode] = useState<string>()
  const [parts, setParts] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  if (!review.source_current || options.length === 0) return null

  async function save() {
    if (!code || saving || !reason.trim() || parts.length !== review.segments.length ||
        parts.some(value => !/^-?\d+(\.\d{1,4})?$/.test(value.trim()))) {
      setError('请填写每段金额和归属依据。没有分配金额的日期段请填写 0。')
      return
    }
    setSaving(true)
    setError('')
    try {
      const saved = await api.put<Review>(`/v1/payroll/secondment-review/${detailId}`,
        { expected_token: review.token, reason: reason.trim(), items: { [code]: parts.map(value => value.trim()) } })
      onSaved(saved)
    } catch (err) {
      setError(errorText(err, '暂时无法保存分段金额。'))
    } finally {
      setSaving(false)
    }
  }

  return <Card title="登记薪资项的部门归属" size="small">
    <Space direction="vertical" style={{ width: '100%' }}>
      <Select aria-label="待核对的薪资项" placeholder="选择薪资项" value={code} disabled={saving} options={options}
        onChange={(value: string) => { setCode(value); setError(''); setParts(review.segments.map(segment =>
          segment.items.find(item => item.item_code === value)?.amount ?? '')) }} style={{ width: '100%' }} />
      {code && review.segments.map((segment, index) => <Space key={segmentKey(segment)} wrap>
        <label htmlFor={`secondment-amount-${index}`}>
          {departments.find(department => department.id === segment.department_id)?.name ?? '所属部门'} {segment.start_date} 至 {segment.end_date}
        </label>
        <Input id={`secondment-amount-${index}`} placeholder="分段金额" inputMode="decimal" disabled={saving}
          value={parts[index]} onChange={event => setParts(old => old.map((part, pos) => pos === index ? event.target.value : part))} />
      </Space>)}
      <Input.TextArea aria-label="金额归属依据" placeholder="填写金额归属依据" maxLength={300} disabled={saving}
        value={reason} onChange={event => setReason(event.target.value)} />
      {error && <Alert showIcon type="error" message={error} />}
      <Button type="primary" loading={saving} disabled={!code} onClick={() => void save()}>保存分段金额</Button>
    </Space>
  </Card>
}

function CompanyReview({ detailId, departments, canEdit, onSave, onClose }: {
  detailId: number; departments: Department[]; canEdit: boolean; onSave: () => void; onClose: () => void
}) {
  const original = useSecondmentData<Review>(`/v1/payroll/secondment-review/${detailId}`, '暂时无法读取整单核对资料。')
  const [saved, setSaved] = useState<Review>()
  const review = saved ?? original.data
  return <Modal title="核对借调工资整单" open width={760} footer={null} onCancel={onClose}>
    {original.loading && <Spin />}
    {original.error && <Alert showIcon type="error" message={original.error} />}
    {review && <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap><span>应发 {amountText(review.statement.gross_pay)}</span><span>个税 {amountText(review.statement.tax)}</span>
        <span>实发 {amountText(review.statement.net_pay)}</span></Space>
      {!review.source_current && <Alert showIcon type="warning" message="考勤或工资依据已变化，请核对后重新试算。" />}
      <Segments segments={review.segments} departments={departments} />
      <Card title="待分段核对" size="small"><LineTable lines={review.unassigned} empty="没有待确认归属的薪资项。" /></Card>
      {review.personal_items.length > 0 && <Card title="个人月度薪资项" size="small">
        <LineTable lines={review.personal_items} empty="没有个人月度薪资项。" />
      </Card>}
      {canEdit && review.status === 'draft' && <AllocationEditor key={review.token} detailId={detailId}
        review={review} departments={departments} onSaved={value => { setSaved(value); onSave() }} />}
    </Space>}
  </Modal>
}

export default function SecondmentPayrollPanel({ period, canEdit }: { period: string; canEdit: boolean }) {
  const [department, setDepartment] = useState<number>()
  const [employee, setEmployee] = useState<number>()
  const [task, setTask] = useState<number>()
  const [reviewId, setReviewId] = useState<number>()
  const departments = useSecondmentData<{ items: Department[] }>('/v1/hr/secondments/departments', '暂时无法读取部门。')
  const query = department ? new URLSearchParams({ department_id: String(department), period }).toString() : ''
  const loans = useSecondmentData<{ items: Secondment[] }>(query ? `/v1/hr/secondments?${query}` : undefined, '暂时无法读取当期借调员工。')
  const loan = loans.data?.items.find(item => item.id === employee)
  const base = loan ? `/v1/payroll/secondments/${loan.id}` : undefined
  const tasks = useSecondmentData<{ items: Task[] }>(base ? `${base}/tasks?${query}` : undefined, '暂时无法读取借调工资方案。')
  const activeTask = tasks.data?.items.length === 1 ? tasks.data.items[0].id : tasks.data?.items.find(item => item.id === task)?.id
  const wages = useSecondmentData<DepartmentWage>(base && activeTask ? `${base}/details?${query}&task_id=${activeTask}` : undefined,
    '暂时无法读取本部门借调工资。')
  const error = departments.error ?? loans.error ?? tasks.error ?? wages.error
  const options = departments.data?.items ?? []

  useEffect(() => { setEmployee(undefined); setTask(undefined); setReviewId(undefined) }, [period])
  return <Card title="借调工资分段" size="small">
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Space wrap>
        <Typography.Text type="secondary">工资月份 {period}</Typography.Text>
        <Select aria-label="核对部门" placeholder="选择部门" value={department} loading={departments.loading}
          onChange={(value: number) => { setDepartment(value); setEmployee(undefined); setTask(undefined); setReviewId(undefined) }}
          options={options.map(item => ({ value: item.id, label: item.name }))} style={{ minWidth: 160 }} />
        <Select aria-label="借调员工" placeholder="选择借调员工" value={loan?.id} disabled={!department} loading={loans.loading}
          showSearch optionFilterProp="label" style={{ minWidth: 200 }}
          onChange={(value: number) => { setEmployee(value); setTask(undefined); setReviewId(undefined) }}
          options={loans.data?.items.map(item => ({ value: item.id, label: `${item.employee_name}（${item.employee_no}）` }))} />
        {Boolean(tasks.data && tasks.data.items.length > 1) && <Select aria-label="工资方案" placeholder="选择工资方案"
          value={activeTask} options={tasks.data?.items.map(item => ({ value: item.id, label: item.scheme_name }))}
          onChange={(value: number) => { setTask(value); setReviewId(undefined) }} style={{ minWidth: 160 }} />}
      </Space>
      {error && <Alert showIcon type="error" message={error} action={<Button onClick={() => {
        if (departments.error) departments.refresh(); else if (loans.error) loans.refresh();
        else if (tasks.error) tasks.refresh(); else wages.refresh()
      }}>重试</Button>} />}
      {(tasks.loading || wages.loading) && <Spin />}
      {tasks.data?.items.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这个部门在所选月份没有可核对的借调工资。" />}
      {wages.data && <>
        <Typography.Text type="secondary">{wages.data.status === 'draft' ? '工资草稿' : '已保存的工资'}
          {wages.data.review_pending ? ' · 有薪资项待薪资专员核对' : ''}</Typography.Text>
        <Segments segments={wages.data.segments} departments={options} />
        {wages.data.review_detail_id && <Button onClick={() => setReviewId(wages.data?.review_detail_id)}>核对借调工资整单</Button>}
      </>}
    </Space>
    {reviewId && <CompanyReview key={reviewId} detailId={reviewId} departments={options} canEdit={canEdit}
      onSave={wages.refresh} onClose={() => setReviewId(undefined)} />}
  </Card>
}
