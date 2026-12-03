import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Alert, Button, Card, Checkbox, Descriptions, Empty, Form, Input, InputNumber, List, Select, Space, Spin } from 'antd'

import type { CurrentUser } from '../api/client'
import {
  trainingLearningApi, type CourseResource, type LearningDetail, type LearningRecord, type LearningTask,
} from '../api/training-learning'
import { accessSignature, canAccess } from '../utils/role-access'
import { useRoleAccess } from './RoleAccess'

type ReadyLearning = Extract<LearningDetail, { assignment: { id: number } }>

function hasAssignment(detail: LearningDetail): detail is ReadyLearning {
  return detail.assignment !== null
}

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
  return <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
}

function Detail({ detail, actions, recordActions }: {
  detail: ReadyLearning
  actions?: ReactNode
  recordActions?: (record: LearningRecord) => ReactNode
}) {
  const { assignment, progress } = detail
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 2 }} items={[
      { key: 'schedule', label: '学习期限', children: <>{assignment.assigned_on} 至 {assignment.due_on}</> },
      { key: 'minutes', label: '有效学习分钟', children: <>{progress.effective_minutes} / {progress.target_minutes} 分钟</> },
      { key: 'completion', label: '办理进度', children: progress.completed ? '已完成' : '进行中' },
      { key: 'exam', label: '考试', children: !progress.exam_required ? '无需考试' : progress.exam_passed ? '已通过'
        : progress.exam_attempted ? '尚未通过' : '待参加' },
      { key: 'attendance', label: '签到', children: detail.check_in ? `已签到（${detail.check_in.attendance_on}）`
        : assignment.requires_attendance ? '待签到' : '未要求签到' },
    ]} />
    {detail.materials.length > 0 && <List size="small" header="课件" dataSource={detail.materials}
      renderItem={item => <List.Item>{materialLink(item)}</List.Item>} />}
    {actions}
    <List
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
    />
    {detail.certificate && <Card size="small" title="培训证书">
      <Descriptions size="small" column={1} items={[
        { key: 'number', label: '证书编号', children: detail.certificate.number },
        { key: 'person', label: '员工', children: detail.certificate.employee_name },
        { key: 'training', label: '培训', children: detail.certificate.training_title },
        { key: 'minutes', label: '有效学习分钟', children: detail.certificate.effective_minutes },
        { key: 'issued', label: '签发日期', children: detail.certificate.issued_at.slice(0, 10) },
      ]} />
    </Card>}
  </Space>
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
  if (!hasAssignment(detail)) return can() && detail.plan_status === 'published'
    ? <AssignmentForm enrollmentId={enrollmentId} refresh={refresh} />
    : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚未分配学习任务" />
  const writable = can() && detail.plan_status === 'published'
  const mayComplete = detail.progress.effective_minutes >= detail.progress.target_minutes
    && (!detail.assignment.requires_attendance || !!detail.check_in)
  return <Detail detail={detail}
    actions={writable && !detail.progress.completed && <Space direction="vertical">
      {complete.error && <Feedback error={complete.error} />}
      <Button loading={complete.busy} disabled={!mayComplete}
        onClick={() => void complete.submit(() => trainingLearningApi.complete(enrollmentId))}>确认学习完成</Button>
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
  if (error) return <Feedback error={error} retry={refresh} />
  if (!detail || !hasAssignment(detail)) return <Spin />
  return <Detail detail={detail} actions={detail.plan_status === 'published' &&
    <ReportForm enrollmentId={enrollmentId} refresh={refresh} />} />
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
  return <Card size="small" title="我的学习任务">
    {failure ? <Feedback error={failure} retry={() => setVersion(value => value + 1)} />
      : !choices ? <Spin />
        : selected === undefined ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无分配的学习任务" />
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
  const [form] = Form.useForm<{ title: string; url: string }>()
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
          renderItem={item => <List.Item>{materialLink(item)}</List.Item>} />
        : <Spin />}
    {error && <Feedback error={error} />}
    {can() && <Form layout="vertical" form={form} onFinish={value => void submit(async () => {
      await trainingLearningApi.addResource(courseId, value)
      form.resetFields()
    })}>
      <Form.Item name="title" label="课件名称" rules={[{ required: true, whitespace: true }]}>
        <Input maxLength={128} />
      </Form.Item>
      <Form.Item name="url" label="课件链接" rules={[{ required: true, type: 'url' }]}>
        <Input maxLength={2048} />
      </Form.Item>
      <Button htmlType="submit" loading={busy}>添加课件</Button>
    </Form>}
  </Space>
}

export function TrainingLearningCourseResources({ courseId }: { courseId: number }) {
  return <CourseResources key={courseId} courseId={courseId} />
}
