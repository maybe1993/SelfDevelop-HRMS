/**
 * 培训管理页：课程 → 计划 → 报名 → 题库 → 组卷。
 *
 * 易用性设计：
 * - 组卷配额用数字输入，留 0 表示"不限难度"；题量不足时
 *   后端的可读错误（差几题）直接透出，出题人立刻知道补什么
 * - 生成试卷展示 seed——同 seed 可复现同卷，申诉追溯有依据
 * - 报名/出勤/成绩一行内完成，HR 不用跳页
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, DatePicker, Form, Input, InputNumber, Modal,
  Segmented, Select, Space, Table, Tag, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined, FileTextOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  trainingApi,
  type ExamQuestionItem,
  type TrainingCourse,
  type TrainingEnrollment,
} from '../api/training'
import { orgApi, type Employee } from '../api/client'
import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

const { Text } = Typography

const KINDS = [
  { value: 'single', label: '单选题', hasOptions: true },
  { value: 'multi', label: '多选题', hasOptions: true },
  { value: 'true_false', label: '判断题', hasOptions: false },
]

export default function TrainingPage() {
  const [tab, setTab] = useState<string>('plans')
  const [courses, setCourses] = useState<TrainingCourse[]>([])
  const [questions, setQuestions] = useState<ExamQuestionItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [courseModal, setCourseModal] = useState(false)
  const [planModal, setPlanModal] = useState(false)
  const [questionModal, setQuestionModal] = useState(false)
  const [paperModal, setPaperModal] = useState(false)
  const [enrollModal, setEnrollModal] = useState(false)
  const [enrollPlanId, setEnrollPlanId] = useState<number | null>(null)
  const [enrollments, setEnrollments] = useState<TrainingEnrollment[]>([])
  const [employees, setEmployees] = useState<Employee[]>([])
  const [courseForm] = Form.useForm()
  const [planForm] = Form.useForm()
  const [questionForm] = Form.useForm()
  const [paperForm] = Form.useForm()
  const [enrollForm] = Form.useForm()
  const { message: toast, modal } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [cs, qs] = await Promise.all([
        trainingApi.listCourses(),
        trainingApi.listQuestions(),
      ])
      setCourses(cs)
      setQuestions(qs)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (enrollModal && employees.length === 0) {
      orgApi.listEmployees({ page_size: 200 }).then((res) => {
        setEmployees(res.items)
      }).catch(() => undefined)
    }
  }, [enrollModal, employees.length])

  /* ---- 课程 ---- */
  const createCourse = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const res = await trainingApi.createCourse({
        code: String(values.code),
        name: String(values.name),
        category: values.category ? String(values.category) : undefined,
        description: values.description ? String(values.description) : undefined,
        duration_hours: Number(values.duration_hours ?? 1),
      })
      toast.success(res.message)
      setCourseModal(false)
      courseForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  const publishCourse = (course: TrainingCourse) => {
    modal.confirm({
      title: `发布课程「${course.name}」？`,
      content: '发布后才能创建培训计划。',
      okText: '发布',
      onOk: async () => {
        const res = await trainingApi.publishCourse(course.id)
        toast.success(res.message)
        await load()
      },
    })
  }

  /* ---- 计划 ---- */
  const createPlan = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const d = values.training_date as unknown as { format: (f: string) => string }
      const res = await trainingApi.createPlan({
        course_id: Number(values.course_id),
        title: String(values.title),
        training_date: d.format('YYYY-MM-DD'),
        location: values.location ? String(values.location) : undefined,
        capacity: Number(values.capacity ?? 50),
      })
      toast.success(res.message)
      setPlanModal(false)
      planForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  /* ---- 报名管理 ---- */
  const openEnrollments = async (planId: number) => {
    setEnrollPlanId(planId)
    setEnrollModal(true)
    try {
      setEnrollments(await trainingApi.listEnrollments(planId))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '加载失败')
    }
  }

  const enrollEmployee = async (values: Record<string, unknown>) => {
    if (enrollPlanId == null) return
    setBusy(true)
    try {
      const res = await trainingApi.enroll(enrollPlanId, Number(values.employee_id))
      toast.success(res.message)
      enrollForm.resetFields()
      setEnrollments(await trainingApi.listEnrollments(enrollPlanId))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '报名失败')
    } finally {
      setBusy(false)
    }
  }

  const recordResult = (enrollmentId: number, status: string) => {
    const needScore = status === 'completed'
    let scoreValue = 0
    modal.confirm({
      title: needScore ? '记录成绩' : '确认记录？',
      content: needScore ? (
        <InputNumber
          min={0}
          max={100}
          defaultValue={60}
          style={{ width: '100%', marginTop: 8 }}
          onChange={(v) => {
            scoreValue = Number(v ?? 0)
          }}
          placeholder="0-100"
        />
      ) : undefined,
      okText: '确定',
      onOk: async () => {
        try {
          const res = await trainingApi.recordResult(
            enrollmentId, status, needScore ? scoreValue : undefined,
          )
          toast.success(res.message)
          if (enrollPlanId != null) {
            setEnrollments(await trainingApi.listEnrollments(enrollPlanId))
          }
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '记录失败')
        }
      },
    })
  }

  /* ---- 题库 ---- */
  const createQuestion = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const qtype = String(values.question_type)
      const rawOpts = String(values.options_text ?? '')
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean)
      const res = await trainingApi.createQuestion({
        course_id: values.course_id ? Number(values.course_id) : null,
        question_type: qtype,
        stem: String(values.stem),
        options: qtype === 'true_false' ? undefined : rawOpts,
        answer: String(values.answer).toUpperCase(),
        difficulty: Number(values.difficulty ?? 1),
      })
      toast.success(res.message)
      setQuestionModal(false)
      questionForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '录入失败')
    } finally {
      setBusy(false)
    }
  }

  /* ---- 组卷 ---- */
  const generatePaper = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const res = await trainingApi.generatePaper({
        course_id: Number(values.course_id),
        title: String(values.title),
        quotas: {
          single: { '0': Number(values.single ?? 0) },
          multi: { '0': Number(values.multi ?? 0) },
          true_false: { '0': Number(values.tf ?? 0) },
        },
      })
      toast.success(res.message)
      setPaperModal(false)
      paperForm.resetFields()
    } catch (e) {
      // 题量不足的错误会说明缺哪个题型、差几题
      toast.error(e instanceof Error ? e.message : '组卷失败')
    } finally {
      setBusy(false)
    }
  }

  const courseColumns: ColumnsType<TrainingCourse> = [
    { title: '编码', dataIndex: 'code', width: 100 },
    { title: '名称', dataIndex: 'name', width: 180 },
    { title: '分类', dataIndex: 'category', width: 100 },
    { title: '课时', dataIndex: 'duration_hours', width: 70 },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) =>
        s === 'published'
          ? <Tag color="green">已发布</Tag>
          : <Tag>草稿</Tag>,
    },
    {
      title: '操作', width: 160,
      render: (_, c) => (
        <Space size={4}>
          {c.status === 'draft' && (
            <Button size="small" onClick={() => publishCourse(c)}>发布</Button>
          )}
          {c.status === 'published' && (
            <Button size="small" onClick={() => {
              setTab('plans')
              void openEnrollments(c.id)
            }}>
              报名管理
            </Button>
          )}
        </Space>
      ),
    },
  ]

  const questionColumns: ColumnsType<ExamQuestionItem> = [
    { title: 'ID', dataIndex: 'id', width: 60 },
    {
      title: '题型', dataIndex: 'question_type', width: 80,
      render: (t: string) => <Tag>{t === 'single' ? '单选' : t === 'multi' ? '多选' : '判断'}</Tag>,
    },
    { title: '题干', dataIndex: 'stem', ellipsis: true },
    {
      title: '难度', dataIndex: 'difficulty', width: 70,
      render: (d: number) => (d === 3 ? <Tag color="red">难</Tag> : d === 2 ? <Tag color="orange">中</Tag> : <Tag>易</Tag>),
    },
  ]

  const enrollColumns: ColumnsType<TrainingEnrollment> = [
    { title: '工号', dataIndex: 'employee_no', width: 90 },
    { title: '姓名', dataIndex: 'employee_name', width: 100 },
    { title: '成绩', dataIndex: 'score', width: 70,
      render: (v: number | null) => (v == null ? '-' : v) },
    {
      title: '操作', width: 220,
      render: (_, e) => (
        <Space size={4}>
          <Button size="small" onClick={() => recordResult(e.enrollment_id, 'attended')}>出勤</Button>
          <Button size="small" type="primary" onClick={() => recordResult(e.enrollment_id, 'completed')}>完成+成绩</Button>
          <Button size="small" danger onClick={() => recordResult(e.enrollment_id, 'absent')}>缺勤</Button>
        </Space>
      ),
    },
  ]

  const publishedCourses = courses.filter((c) => c.status === 'published')

  if (loading) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="培训管理" />
        <LoadingSkeleton />
      </div>
    )
  }
  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="培训管理" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="培训管理"
        description="课程 → 培训计划 → 报名与记录；题库支持按题型×难度随机组卷，试卷可复现。"
      />

      <Space style={{ marginBottom: 16 }} wrap>
        <Segmented
          value={tab}
          onChange={(v) => setTab(String(v))}
          options={[
            { value: 'plans', label: '课程与计划' },
            { value: 'questions', label: '题库' },
          ]}
        />
        {tab === 'plans' && (
          <>
            <Button icon={<PlusOutlined />} onClick={() => setCourseModal(true)}>新建课程</Button>
            <Button
              icon={<PlusOutlined />}
              disabled={publishedCourses.length === 0}
              onClick={() => setPlanModal(true)}
            >
              排培训计划
            </Button>
          </>
        )}
        {tab === 'questions' && (
          <>
            <Button icon={<PlusOutlined />} onClick={() => setQuestionModal(true)}>录入题目</Button>
            <Button
              icon={<FileTextOutlined />}
              disabled={questions.length === 0}
              onClick={() => setPaperModal(true)}
            >
              随机组卷
            </Button>
          </>
        )}
        <Button icon={<ReloadOutlined />} onClick={load} />
      </Space>

      {tab === 'plans' && (
        <Card title={`课程（${courses.length}）`}>
          <Table
            rowKey="id"
            size="small"
            columns={courseColumns}
            dataSource={courses}
            pagination={false}
            expandable={{
              expandedRowRender: () => (
                <Text type="secondary">
                  计划与报名管理：在该课程的计划发布后，通过员工端或下方报名入口操作。
                </Text>
              ),
            }}
            locale={{ emptyText: '还没有课程——点「新建课程」开始' }}
          />
        </Card>
      )}

      {tab === 'questions' && (
        <Card title={`题库（${questions.length} 题）`}>
          <Table
            rowKey="id"
            size="small"
            columns={questionColumns}
            dataSource={questions}
            pagination={{ pageSize: 20 }}
          />
        </Card>
      )}

      {/* 课程 Modal */}
      <Modal
        title="新建课程"
        open={courseModal}
        onCancel={() => setCourseModal(false)}
        onOk={() => courseForm.submit()}
        confirmLoading={busy}
        okText="创建"
      >
        <Form form={courseForm} layout="vertical" onFinish={createCourse}>
          <Space size={12}>
            <Form.Item name="code" label="编码" rules={[{ required: true }]}>
              <Input placeholder="SAFE-101" />
            </Form.Item>
            <Form.Item name="name" label="名称" rules={[{ required: true }]}>
              <Input placeholder="安全生产培训" />
            </Form.Item>
          </Space>
          <Form.Item name="category" label="分类" initialValue="general">
            <Select
              options={[
                { value: 'general', label: '通用' },
                { value: 'safety', label: '安全' },
                { value: 'skill', label: '技能' },
                { value: 'compliance', label: '合规' },
              ]}
            />
          </Form.Item>
          <Form.Item name="duration_hours" label="课时（小时）" initialValue={1}>
            <InputNumber min={0.5} max={99} step={0.5} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 计划 Modal */}
      <Modal
        title="排培训计划"
        open={planModal}
        onCancel={() => setPlanModal(false)}
        onOk={() => planForm.submit()}
        confirmLoading={busy}
        okText="创建"
      >
        <Form form={planForm} layout="vertical" onFinish={createPlan}>
          <Form.Item name="course_id" label="课程" rules={[{ required: true }]}>
            <Select
              options={publishedCourses.map((c) => ({ value: c.id, label: c.name }))}
              placeholder="只能选择已发布课程"
            />
          </Form.Item>
          <Form.Item name="title" label="计划标题" rules={[{ required: true }]}>
            <Input placeholder="如 2026年10月安全培训" />
          </Form.Item>
          <Form.Item name="training_date" label="培训日期" rules={[{ required: true }]}>
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Space size={12}>
            <Form.Item name="location" label="地点">
              <Input placeholder="如 3号会议室" />
            </Form.Item>
            <Form.Item name="capacity" label="名额" initialValue={50}>
              <InputNumber min={1} max={1000} style={{ width: 100 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>

      {/* 题目录入 */}
      <Modal
        title="录入题目"
        open={questionModal}
        onCancel={() => setQuestionModal(false)}
        onOk={() => questionForm.submit()}
        confirmLoading={busy}
        okText="录入"
      >
        <Form form={questionForm} layout="vertical" onFinish={createQuestion}>
          <Form.Item name="question_type" label="题型" rules={[{ required: true }]}>
            <Select options={KINDS.map((k) => ({ value: k.value, label: k.label }))} placeholder="选择题型" />
          </Form.Item>
          <Form.Item name="stem" label="题干" rules={[{ required: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item
            noStyle
            shouldUpdate={(prev, cur) => prev.question_type !== cur.question_type}
          >
            {({ getFieldValue }) =>
              getFieldValue('question_type') !== 'true_false' && getFieldValue('question_type') ? (
                <Form.Item
                  name="options_text"
                  label="选项（每行一个，自动编号 A/B/C/D）"
                  rules={[{ required: true, message: '选择题必须提供选项' }]}
                >
                  <Input.TextArea rows={4} placeholder={'安全帽\n反光衣\n手机\n手套'} />
                </Form.Item>
              ) : getFieldValue('question_type') === 'true_false' ? (
                <Alert type="info" showIcon message="判断题选项自动为 正确/错误" style={{ marginBottom: 16 }} />
              ) : null
            }
          </Form.Item>
          <Space size={12}>
            <Form.Item name="answer" label="答案" rules={[{ required: true }]}>
              <Input placeholder="如 A 或 ABD" style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="difficulty" label="难度" initialValue={1}>
              <Select
                style={{ width: 100 }}
                options={[
                  { value: 1, label: '易' },
                  { value: 2, label: '中' },
                  { value: 3, label: '难' },
                ]}
              />
            </Form.Item>
          </Space>
          <Form.Item name="course_id" label="关联课程（可选）">
            <Select
              allowClear
              options={courses.map((c) => ({ value: c.id, label: c.name }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      {/* 组卷 */}
      <Modal
        title="随机组卷"
        open={paperModal}
        onCancel={() => setPaperModal(false)}
        onOk={() => paperForm.submit()}
        confirmLoading={busy}
        okText="生成试卷"
      >
        <Form form={paperForm} layout="vertical" onFinish={generatePaper}>
          <Form.Item name="course_id" label="课程" rules={[{ required: true }]}>
            <Select options={courses.map((c) => ({ value: c.id, label: c.name }))} />
          </Form.Item>
          <Form.Item name="title" label="试卷标题" rules={[{ required: true }]}>
            <Input placeholder="如 安全培训 A 卷" />
          </Form.Item>
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message="配额为各题型的题量（不限难度）；题库不足时会提示差几题。"
          />
          <Space size={12}>
            <Form.Item name="single" label="单选题数" initialValue={5}>
              <InputNumber min={0} max={100} style={{ width: 90 }} />
            </Form.Item>
            <Form.Item name="multi" label="多选题数" initialValue={0}>
              <InputNumber min={0} max={100} style={{ width: 90 }} />
            </Form.Item>
            <Form.Item name="tf" label="判断题数" initialValue={5}>
              <InputNumber min={0} max={100} style={{ width: 90 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>

      {/* 报名管理 */}
      <Modal
        title="报名与培训记录"
        open={enrollModal}
        onCancel={() => setEnrollModal(false)}
        footer={null}
        width={640}
      >
        <Form form={enrollForm} layout="inline" onFinish={enrollEmployee} style={{ marginBottom: 12 }}>
          <Form.Item name="employee_id" rules={[{ required: true, message: '选员工' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              style={{ width: 220 }}
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
              placeholder="选择员工报名"
            />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={busy}>报名</Button>
        </Form>
        <Table
          rowKey="enrollment_id"
          size="small"
          columns={enrollColumns}
          dataSource={enrollments}
          pagination={false}
          locale={{ emptyText: '还没有人报名' }}
        />
      </Modal>
    </div>
  )
}
