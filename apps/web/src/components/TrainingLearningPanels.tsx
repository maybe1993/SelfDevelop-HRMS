import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Alert, Button, Card, Checkbox, Descriptions, Empty, Form, Input, InputNumber, List, Popconfirm, Radio, Select, Space, Spin } from 'antd'

import type { CurrentUser } from '../api/client'
import {
  trainingLearningApi, type CourseResource, type LearningDetail, type LearningPlanPolicy, type LearningRecord, type LearningTask,
} from '../api/training-learning'
import { accessSignature, canAccess } from '../utils/role-access'
import { useRoleAccess } from './RoleAccess'

function errorText(error: unknown) {
  return error instanceof Error ? error.message : '这项操作暂未完成，请重试。'
}

function useDetail(enrollmentId: number, managed: boolean) {
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<{ revision: number; detail?: LearningDetail; error?: string }>()
  useEffect(() => {
    let active = true
    const read = managed ? trainingLearningApi.adminDetail : trainingLearningApi.ownDetail
    void read(enrollmentId).then(
      detail => { if (active) setResult({ revision, detail }) },
      error => { if (active) setResult({ revision, error: errorText(error) }) },
    )
    return () => { active = false }
  }, [enrollmentId, managed, revision])
  return {
    detail: result?.revision === revision ? result.detail : undefined,
    error: result?.revision === revision ? result.error : undefined,
    refresh: () => setRevision(value => value + 1),
  }
}

function useAction(refresh: () => void) {
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const running = useRef(false)
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])
  async function submit(action: () => Promise<unknown>) {
    if (!active.current || running.current) return
    running.current = true
    setBusy(true)
    setError(undefined)
    try {
      await action()
      if (active.current) refresh()
    } catch (cause) {
      if (active.current) setError(errorText(cause))
    } finally {
      running.current = false
      if (active.current) setBusy(false)
    }
  }
  return { submit, busy, error }
}

function Feedback({ error, retry }: { error: string; retry?: () => void }) {
  return <Alert type="error" showIcon message={error}
    action={retry && <Button onClick={retry} size="small">重试</Button>} />
}

const recordStatus = { pending: '待复核', confirmed: '已确认', rejected: '已退回' }

function materialLink(item: CourseResource) {
  if (item.filename) return <a href={item.url} download={item.filename}>{item.title}（下载 {item.filename}）</a>
  return <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
}

function Detail({ detail, actions, recordActions }: {
  detail: LearningDetail
  actions?: ReactNode
  recordActions?: (record: LearningRecord) => ReactNode
}) {
  const { assignment, progress } = detail
  const attendance = detail.check_in
  const startsAt = detail.policy.check_in_starts_at
  const endsAt = detail.policy.check_in_ends_at
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    {assignment && progress ? <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 2 }} items={[
      { key: 'schedule', label: '学习期限', children: <>{assignment.assigned_on} 至 {assignment.due_on}</> },
      { key: 'minutes', label: '有效学习分钟', children: <>{progress.effective_minutes} / {progress.target_minutes} 分钟</> },
      { key: 'completion', label: '办理进度', children: progress.completed ? '已完成' : '进行中' },
      { key: 'exam', label: '考试', children: !progress.exam_required ? '无需考试' : progress.exam_passed ? '已通过'
        : progress.exam_attempted ? '尚未通过' : '待参加' },
    ]} /> : <span>尚未分配学习任务。</span>}
    {(attendance || startsAt || assignment?.requires_attendance) && <Descriptions size="small" column={1} items={[
      { key: 'attendance', label: '签到', children: attendance
        ? `${attendance.source === 'administrator' ? '已补登' : '已签到'}（${attendance.attendance_on}）` : '待签到' },
      ...(startsAt && endsAt ? [{ key: 'window', label: '可签到时间（上海）',
        children: `${startsAt.slice(0, 16).replace('T', ' ')} 至 ${endsAt.slice(0, 16).replace('T', ' ')}` }] : []),
      ...(attendance?.recorded_by ? [{ key: 'operator', label: '操作人', children: attendance.recorded_by }] : []),
      ...(attendance?.note ? [{ key: 'reason', label: '补登原因', children: attendance.note }] : []),
    ]} />}
    {detail.materials.length > 0 && <List size="small" header="课件" dataSource={detail.materials}
      renderItem={item => <List.Item>{materialLink(item)}</List.Item>} />}
    {actions}
    {assignment && <List
      size="small"
      header="学习记录"
      dataSource={detail.records}
      locale={{ emptyText: '暂无学习记录' }}
      renderItem={record => <List.Item>
        <Space direction="vertical" size={2}>
          <strong>{record.study_on} · {recordStatus[record.status]}</strong>
          <span>{record.detail} · 申报 {record.reported_minutes} 分钟
            {record.effective_minutes !== null && ` · 确认 ${record.effective_minutes} 分钟`}</span>
          {record.review_note && <span>复核说明：{record.review_note}</span>}
          {recordActions?.(record)}
        </Space>
      </List.Item>}
    />}
    {detail.certificate && <Card size="small" title="培训证书">
      <Descriptions size="small" column={1} items={[
        { key: 'number', label: '证书编号', children: detail.certificate.number },
        { key: 'person', label: '员工', children: detail.certificate.employee_name },
        { key: 'training', label: '培训', children: detail.certificate.training_title },
        { key: 'minutes', label: '有效学习分钟', children: detail.certificate.effective_minutes },
        { key: 'issued', label: '签发日期', children: detail.certificate.issued_on },
      ]} />
    </Card>}
  </Space>
}

function AdminCheckIn({ detail, enrollmentId, refresh }: {
  detail: LearningDetail; enrollmentId: number; refresh: () => void
}) {
  const { busy, error, submit } = useAction(refresh)
  const [open, setOpen] = useState(false)
  const startsAt = detail.policy.check_in_starts_at
  const endsAt = detail.policy.check_in_ends_at
  if (!startsAt || !endsAt || detail.check_in || Date.now() < Date.parse(endsAt)) return null
  if (!open) return <Button onClick={() => setOpen(true)}>补登签到</Button>
  return <Form layout="vertical" onFinish={(values: { attendance_on: string; note: string }) => {
    void submit(() => trainingLearningApi.correctCheckIn(enrollmentId, values))
  }}>
    {error && <Feedback error={error} />}
    <Form.Item name="attendance_on" label="实际出席日期" rules={[{ required: true }]}>
      <Input type="date" min={startsAt.slice(0, 10)} max={endsAt.slice(0, 10)} />
    </Form.Item>
    <Form.Item name="note" label="补登原因" rules={[{ required: true, whitespace: true }]}>
      <Input.TextArea maxLength={300} autoSize={{ minRows: 2 }} />
    </Form.Item>
    <Button htmlType="submit" loading={busy}>保存补登</Button>
  </Form>
}

function AssignmentForm({ enrollmentId, refresh }: { enrollmentId: number; refresh: () => void }) {
  const { submit, busy, error } = useAction(refresh)
  return <Form layout="vertical" initialValues={{ requires_attendance: false }}
    onFinish={(value: { target_minutes: number; due_on: string; requires_attendance: boolean }) => {
      void submit(() => trainingLearningApi.assign(enrollmentId, value))
    }}>
    {error && <Feedback error={error} />}
    <Space wrap align="start">
      <Form.Item name="target_minutes" label="目标学习分钟" rules={[{ required: true }]}>
        <InputNumber min={1} max={100000} precision={0} />
      </Form.Item>
      <Form.Item name="due_on" label="截止日期" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
    </Space>
    <Form.Item name="requires_attendance" valuePropName="checked">
      <Checkbox>此任务需要签到</Checkbox>
    </Form.Item>
    <Button htmlType="submit" type="primary" loading={busy}>分配学习任务</Button>
  </Form>
}

function ReviewForm({ enrollmentId, record, refresh }: {
  enrollmentId: number; record: LearningRecord; refresh: () => void
}) {
  const { submit, error, busy } = useAction(refresh)
  const [decision, setDecision] = useState<'confirm' | 'reject'>('confirm')
  return <Form layout="vertical" initialValues={{ effective_minutes: record.reported_minutes }}
    onFinish={(value: { effective_minutes?: number; note: string }) => {
      if (decision === 'confirm' && value.effective_minutes === undefined) return
      void submit(() => trainingLearningApi.review(enrollmentId, record.id, {
        effective_minutes: decision === 'confirm' ? value.effective_minutes ?? null : null, note: value.note,
      }))
    }}>
    {error && <Feedback error={error} />}
    <Space wrap align="start">
      <Form.Item label="办理结果">
        <Select value={decision} onChange={setDecision}
          options={[{ value: 'confirm', label: '确认有效' }, { value: 'reject', label: '退回' }]} />
      </Form.Item>
      {decision === 'confirm' && <Form.Item name="effective_minutes" label="有效分钟" rules={[{ required: true }]}>
        <InputNumber min={1} max={record.reported_minutes} precision={0} />
      </Form.Item>}
    </Space>
    <Form.Item name="note" label="复核说明" rules={[{ required: true, whitespace: true }]}>
      <Input maxLength={300} />
    </Form.Item>
    <Button htmlType="submit" loading={busy}>保存复核</Button>
  </Form>
}

function AdminEnrollment({ enrollmentId }: { enrollmentId: number }) {
  const { can } = useRoleAccess()
  const { detail, error, refresh } = useDetail(enrollmentId, true)
  const complete = useAction(refresh)
  const [reviewing, setReviewing] = useState<number>()
  if (error) return <Feedback error={error} retry={refresh} />
  if (!detail) return <Spin />
  const writable = can() && detail.plan_status === 'published'
  const { assignment, progress } = detail
  const mayComplete = assignment && progress
    && progress.effective_minutes >= progress.target_minutes && (!assignment.requires_attendance || !!detail.check_in)
  return <Detail detail={detail}
    actions={writable && <Space direction="vertical">
      {!assignment && <AssignmentForm enrollmentId={enrollmentId} refresh={refresh} />}
      {assignment && progress && !progress.completed && <>
        {complete.error && <Feedback error={complete.error} />}
        <Button loading={complete.busy} disabled={!mayComplete}
          onClick={() => void complete.submit(() => trainingLearningApi.complete(enrollmentId))}>确认学习完成</Button>
      </>}
      <AdminCheckIn detail={detail} enrollmentId={enrollmentId} refresh={refresh} />
    </Space>}
    recordActions={writable ? record => record.status === 'pending' && (
      reviewing === record.id
        ? <ReviewForm enrollmentId={enrollmentId} record={record} refresh={() => { setReviewing(undefined); refresh() }} />
        : <Button size="small" onClick={() => setReviewing(record.id)}>复核学习记录</Button>
    ) : undefined}
  />
}

export function TrainingLearningEnrollmentPanel({ enrollmentId }: { enrollmentId: number }) {
  return <AdminEnrollment key={enrollmentId} enrollmentId={enrollmentId} />
}

function ReportForm({ enrollmentId, refresh }: { enrollmentId: number; refresh: () => void }) {
  const { busy, error, submit } = useAction(refresh)
  return <Form layout="vertical" onFinish={(value: { study_on: string; minutes: number; detail: string }) => {
    void submit(() => trainingLearningApi.report(enrollmentId, value))
  }}>
    {error && <Feedback error={error} />}
    <Space wrap align="start">
      <Form.Item name="study_on" label="学习日期" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
      <Form.Item name="minutes" label="实际学习分钟" rules={[{ required: true }]}>
        <InputNumber min={1} max={1440} precision={0} />
      </Form.Item>
    </Space>
    <Form.Item name="detail" label="学习内容" rules={[{ required: true, whitespace: true }]}>
      <Input.TextArea rows={2} maxLength={300} />
    </Form.Item>
    <Button htmlType="submit" loading={busy}>提交学习记录</Button>
  </Form>
}

function OwnEnrollment({ enrollmentId }: { enrollmentId: number }) {
  const { detail, error, refresh } = useDetail(enrollmentId, false)
  const checkIn = useAction(refresh)
  if (error) return <Feedback error={error} retry={refresh} />
  if (!detail) return <Spin />
  return <Detail detail={detail} actions={detail.plan_status === 'published' && <Space direction="vertical">
    {!detail.check_in && detail.policy.check_in_starts_at && <>
      {checkIn.error && <Feedback error={checkIn.error} />}
      <Button loading={checkIn.busy} onClick={() => void checkIn.submit(() => trainingLearningApi.checkIn(enrollmentId))}>
        本人签到
      </Button>
    </>}
    {detail.assignment && <ReportForm enrollmentId={enrollmentId} refresh={refresh} />}
  </Space>} />
}

function PortalTasks() {
  const [choices, setChoices] = useState<LearningTask[]>()
  const [selected, setSelected] = useState<number>()
  const [failure, setFailure] = useState<string>()
  const [version, setVersion] = useState(0)
  useEffect(() => {
    let active = true
    void trainingLearningApi.ownTasks().then(
      rows => { if (active) { setChoices(rows); setSelected(rows[0]?.enrollment_id); setFailure(undefined) } },
      error => { if (active) setFailure(errorText(error)) },
    )
    return () => { active = false }
  }, [version])
  return <Card size="small" title="培训学习、签到与证书">
    {failure ? <Feedback error={failure} retry={() => setVersion(value => value + 1)} />
      : !choices ? <Spin />
        : selected === undefined ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无已报名的培训" />
          : <Space direction="vertical" style={{ width: '100%' }}>
              <Select aria-label="选择学习任务" style={{ width: '100%' }} value={selected}
                onChange={setSelected} options={choices.map(row => ({ value: row.enrollment_id, label: row.plan_title }))} />
              <OwnEnrollment key={selected} enrollmentId={selected} />
            </Space>}
  </Card>
}

export function TrainingLearningPortalPanel({ user }: { user?: CurrentUser | null }) {
  return canAccess(user, 'portal:access') ? <PortalTasks key={accessSignature(user)} /> : null
}

function CourseResources({ courseId }: { courseId: number }) {
  const { can } = useRoleAccess()
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<{ items?: CourseResource[]; error?: string }>()
  const refresh = () => setRevision(value => value + 1)
  const { busy, submit, error } = useAction(refresh)
  const [form] = Form.useForm<{ title: string; url?: string }>()
  const [kind, setKind] = useState<'link' | 'file'>('link')
  const [file, setFile] = useState<File>()
  const fileInput = useRef<HTMLInputElement>(null)
  const [edit, setEdit] = useState<{ id: number; title: string }>()
  useEffect(() => {
    let active = true
    void trainingLearningApi.courseResources(courseId).then(
      items => { if (active) setResult({ items }) },
      error => { if (active) setResult({ error: errorText(error) }) },
    )
    return () => { active = false }
  }, [courseId, revision])
  return <Space direction="vertical" style={{ width: '100%' }}>
    {result?.error ? <Feedback error={result.error} retry={refresh} />
      : result?.items ? <List size="small" dataSource={result.items} locale={{ emptyText: '暂无课件' }}
          renderItem={item => <List.Item><Space wrap>
            {materialLink(item)}
            {can() && (edit?.id === item.id ? <>
              <Input aria-label="新的课件名称" value={edit.title} maxLength={128}
                onChange={event => setEdit({ id: item.id, title: event.target.value })} />
              <Button disabled={!edit.title.trim() || busy} onClick={() => void submit(async () => {
                await trainingLearningApi.renameResource(courseId, item.id, edit.title.trim())
                setEdit(undefined)
              })}>保存名称</Button>
              <Button disabled={busy} onClick={() => setEdit(undefined)}>取消改名</Button>
            </> : <>
              <Button type="link" disabled={busy} onClick={() => setEdit({ id: item.id, title: item.title })}>改名</Button>
              <Popconfirm title="撤下这份课件？" description="撤下后员工将无法再打开这份课件。"
                okText="撤下" cancelText="保留" onConfirm={() => submit(() => trainingLearningApi.withdrawResource(courseId, item.id))}>
                <Button type="link" danger disabled={busy}>撤下</Button>
              </Popconfirm>
            </>)}
          </Space></List.Item>} />
        : <Spin />}
    {error && <Feedback error={error} />}
    {can() && <Form layout="vertical" form={form} onFinish={value => void submit(async () => {
      if (kind === 'file') {
        if (!file || file.size === 0 || file.size > 16 * 1024 * 1024) {
          throw new Error('请选择有内容且不超过 16 MB 的课件。较大的资料可填写课件链接。')
        }
        await trainingLearningApi.uploadResource(courseId, value.title.trim(), file)
        setFile(undefined)
        if (fileInput.current) fileInput.current.value = ''
      } else {
        await trainingLearningApi.addResource(courseId, { title: value.title.trim(), url: value.url!.trim() })
      }
      form.resetFields()
    })}>
      <Form.Item name="title" label="课件名称" rules={[{ required: true, whitespace: true }]}>
        <Input maxLength={128} />
      </Form.Item>
      <Form.Item label="课件形式">
        <Radio.Group value={kind} onChange={event => { setKind(event.target.value); setFile(undefined) }}
          options={[{ value: 'link', label: '填写链接' }, { value: 'file', label: '上传文件' }]} />
      </Form.Item>
      {kind === 'link' ? <Form.Item name="url" label="课件链接" rules={[{ required: true, type: 'url' }]}>
        <Input maxLength={2048} />
      </Form.Item> : <Form.Item label="课件文件" required extra="每份文件最多 16 MB，较大文件可填写链接。">
        <input aria-label="选择课件文件" ref={fileInput} type="file" onChange={event => setFile(event.target.files?.[0])} />
      </Form.Item>}
      <Button htmlType="submit" loading={busy}>添加课件</Button>
    </Form>}
  </Space>
}

export function TrainingLearningCourseResources({ courseId }: { courseId: number }) {
  return <CourseResources key={courseId} courseId={courseId} />
}

type PlanPolicyFormValue = Omit<LearningPlanPolicy, 'check_in_starts_at' | 'check_in_ends_at'> & {
  check_in_starts_at?: string
  check_in_ends_at?: string
}

function PolicyForm({ planId, policy, refresh }: {
  planId: number; policy: LearningPlanPolicy & { can_configure: boolean }; refresh: () => void
}) {
  const { can } = useRoleAccess()
  const { busy, error, submit } = useAction(refresh)
  const writable = can() && policy.can_configure
  return <Form layout="vertical" disabled={!writable} initialValues={{
    ...policy,
    check_in_starts_at: policy.check_in_starts_at?.slice(0, 16),
    check_in_ends_at: policy.check_in_ends_at?.slice(0, 16),
  }} onFinish={(values: PlanPolicyFormValue) => {
    if (!writable) return
    void submit(() => trainingLearningApi.savePlanPolicy(planId, {
      ...values,
      check_in_starts_at: values.check_in_starts_at ? `${values.check_in_starts_at}:00+08:00` : null,
      check_in_ends_at: values.check_in_ends_at ? `${values.check_in_ends_at}:00+08:00` : null,
    }))
  }}>
    {error && <Feedback error={error} />}
    <Space wrap align="start">
      <Form.Item name="check_in_starts_at" label="签到开始（上海时间）">
        <Input type="datetime-local" />
      </Form.Item>
      <Form.Item name="check_in_ends_at" label="签到结束（上海时间）">
        <Input type="datetime-local" />
      </Form.Item>
    </Space>
    <Form.Item name="certificate_enabled" valuePropName="checked">
      <Checkbox>达到所选条件后自动发证</Checkbox>
    </Form.Item>
    <Space direction="vertical" size={0}>
      <Form.Item name="certificate_requires_minutes" valuePropName="checked">
        <Checkbox>有效学习分钟达到任务目标</Checkbox>
      </Form.Item>
      <Form.Item name="certificate_requires_check_in" valuePropName="checked">
        <Checkbox>已有签到或管理员补登记录</Checkbox>
      </Form.Item>
      <Form.Item name="certificate_requires_exam" valuePropName="checked">
        <Checkbox>已通过本计划考试</Checkbox>
      </Form.Item>
    </Space>
    {writable && <Button type="primary" htmlType="submit" loading={busy}>保存签到与发证设置</Button>}
  </Form>
}

function PlanPolicy({ planId }: { planId: number }) {
  const [revision, setRevision] = useState(0)
  const refresh = () => setRevision(value => value + 1)
  const [result, setResult] = useState<{ revision: number; policy?: LearningPlanPolicy & { can_configure: boolean }; error?: string }>()
  useEffect(() => {
    let active = true
    void trainingLearningApi.planPolicy(planId).then(
      policy => { if (active) setResult({ revision, policy }) },
      error => { if (active) setResult({ revision, error: errorText(error) }) },
    )
    return () => { active = false }
  }, [planId, revision])
  if (!result || result.revision !== revision) return <Spin />
  if (result.error) return <Feedback error={result.error} retry={refresh} />
  return result.policy ? <PolicyForm policy={result.policy} planId={planId} refresh={refresh} /> : null
}

export function TrainingLearningPlanPolicyPanel({ planId }: { planId: number }) {
  return <PlanPolicy key={planId} planId={planId} />
}
