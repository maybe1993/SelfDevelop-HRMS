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
import dayjs from 'dayjs'
import {
  trainingApi,
  type ExamQuestionItem,
  type PaperListItem,
  type TrainingCourse,
  type TrainingEnrollment,
  type TrainingPlanList,
} from '../api/training'
import { orgApi, type Employee } from '../api/client'
import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

type TrainingPlan = TrainingPlanList

const { Text } = Typography

const KINDS = [
  { value: 'single', label: '单选题', hasOptions: true },
  { value: 'multi', label: '多选题', hasOptions: true },
  { value: 'true_false', label: '判断题', hasOptions: false },
]

export default function TrainingPage() {
  const [tab, setTab] = useState<string>('plans')
  const [courses, setCourses] = useState<TrainingCourse[]>([])
  const [plans, setPlans] = useState<TrainingPlanList[]>([])
  const [questions, setQuestions] = useState<ExamQuestionItem[]>([])
  const [papers, setPapers] = useState<PaperListItem[]>([])
  const [paperDetail, setPaperDetail] = useState<{
    title: string; seed: number; questions: ExamQuestionItem[]
  } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [courseModal, setCourseModal] = useState(false)
  const [planModal, setPlanModal] = useState(false)
  const [questionModal, setQuestionModal] = useState(false)
  const [paperModal, setPaperModal] = useState(false)
  const [enrollModal, setEnrollModal] = useState(false)
  // W13 反馈⑫：计划挂接考试试卷
  const [paperLinkModal, setPaperLinkModal] = useState(false)
  const [paperLinkPlan, setPaperLinkPlan] = useState<TrainingPlanList | null>(null)
  const [paperLinkId, setPaperLinkId] = useState<number | null>(null)
  const [editingCourse, setEditingCourse] = useState<TrainingCourse | null>(null)
  const [editingPlan, setEditingPlan] = useState<TrainingPlan | null>(null)
  const [editingQuestion, setEditingQuestion] = useState<ExamQuestionItem | null>(null)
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
      const [cs, qs, ps, papers] = await Promise.all([
        trainingApi.listCourses(),
        trainingApi.listQuestions(),
        trainingApi.listPlans().catch(() => []),
        trainingApi.listPapers().catch(() => []),
      ])
      setCourses(cs)
      setQuestions(qs)
      setPlans(ps)
      setPapers(papers)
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
      let res: { message: string }
      if (editingCourse) {
        res = await trainingApi.updateCourse(editingCourse.id, {
          name: String(values.name),
          category: values.category ? String(values.category) : undefined,
          description: values.description ? String(values.description) : undefined,
          duration_hours: Number(values.duration_hours ?? 1),
          lecturer: values.lecturer ? String(values.lecturer) : undefined,
          content_outline: values.content_outline ? String(values.content_outline) : undefined,
        })
      } else {
        res = await trainingApi.createCourse({
          code: String(values.code),
          name: String(values.name),
          category: values.category ? String(values.category) : undefined,
          description: values.description ? String(values.description) : undefined,
          duration_hours: Number(values.duration_hours ?? 1),
          lecturer: values.lecturer ? String(values.lecturer) : undefined,
          content_outline: values.content_outline ? String(values.content_outline) : undefined,
        })
      }
      toast.success(res.message)
      setCourseModal(false)
      setEditingCourse(null)
      courseForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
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
      const dateVal = values.training_date as { format: (f: string) => string }
      let res: { message: string }
      if (editingPlan) {
        res = await trainingApi.updatePlan(editingPlan.id, {
          title: String(values.title),
          training_date: dateVal ? dateVal.format('YYYY-MM-DD') : undefined,
          location: values.location ? String(values.location) : undefined,
          capacity: values.capacity ? Number(values.capacity) : undefined,
        })
      } else {
        // W13 反馈⑫：多课程
        const ids = Array.isArray(values.course_ids)
          ? (values.course_ids as unknown[]).map(Number)
          : [Number(values.course_id)]
        res = await trainingApi.createPlan({
          course_id: ids[0],
          course_ids: ids,
          title: String(values.title),
          training_date: dateVal ? dateVal.format('YYYY-MM-DD') : String(values.training_date),
          location: values.location ? String(values.location) : undefined,
          capacity: values.capacity ? Number(values.capacity) : 50,
        })
      }
      toast.success(res.message)
      setPlanModal(false)
      setEditingPlan(null)
      planForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  /* ---- 报名管理 ---- */
  /* W13 反馈⑫：为计划挂接考试试卷（员工端考试入口依据） */
  const openPaperLink = (p: TrainingPlanList) => {
    setPaperLinkPlan(p)
    setPaperLinkModal(true)
  }

  const savePaperLink = async () => {
    if (!paperLinkPlan || paperLinkId == null) {
      toast.warning('请选择试卷')
      return
    }
    setBusy(true)
    try {
      const res = await trainingApi.setPlanPaper(paperLinkPlan.id, paperLinkId)
      toast.success(res.message)
      setPaperLinkModal(false)
      setPaperLinkPlan(null)
      setPaperLinkId(null)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '挂接失败')
    } finally {
      setBusy(false)
    }
  }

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

  /* ---- W11：课程/计划/题目 修改与删除 ---- */

  const openCourseEdit = (c: TrainingCourse) => {
    setEditingCourse(c)
    courseForm.setFieldsValue({
      code: c.code, name: c.name, category: c.category,
      duration_hours: Number(c.duration_hours), description: c.description ?? undefined,
      lecturer: c.lecturer ?? undefined,
      content_outline: c.content_outline ?? undefined,
    })
    setCourseModal(true)
  }

  const removeCourse = (c: TrainingCourse) => {
    modal.confirm({
      title: `删除课程「${c.name}」？`,
      content: '已有培训计划引用时将归档而非删除。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          const res = await trainingApi.deleteCourse(c.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const openPlanEdit = (p: TrainingPlan) => {
    setEditingPlan(p)
    planForm.setFieldsValue({
      course_id: p.course_id, title: p.title,
      training_date: dayjs(p.training_date), location: p.location ?? undefined,
      capacity: p.capacity,
    })
    setPlanModal(true)
  }

  const removePlan = (p: TrainingPlan) => {
    modal.confirm({
      title: `删除计划「${p.title}」？`,
      content: '已有报名时将取消（cancelled）而非删除，报名历史保留。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          const res = await trainingApi.deletePlan(p.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const openQuestionEdit = (q: ExamQuestionItem) => {
    setEditingQuestion(q)
    questionForm.setFieldsValue({
      course_id: q.course_id ?? undefined, question_type: q.question_type,
      stem: q.stem,
      options_text: (q.options ?? []).join('\n'),
      answer: q.answer ?? undefined, difficulty: q.difficulty,
    })
    setQuestionModal(true)
  }

  const removeQuestion = (q: ExamQuestionItem) => {
    modal.confirm({
      title: '停用该题目？',
      content: '停用后不再进入新试卷；已有试卷快照不受影响。',
      okText: '停用', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          const res = await trainingApi.deleteQuestion(q.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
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
      let res: { message: string }
      if (editingQuestion) {
        res = await trainingApi.updateQuestion(editingQuestion.id, {
          course_id: values.course_id ? Number(values.course_id) : null,
          question_type: qtype,
          stem: String(values.stem),
          options: qtype === 'true_false' ? undefined : rawOpts,
          answer: String(values.answer).toUpperCase(),
          difficulty: Number(values.difficulty ?? 1),
        })
      } else {
        res = await trainingApi.createQuestion({
          course_id: values.course_id ? Number(values.course_id) : null,
          question_type: qtype,
          stem: String(values.stem),
          options: qtype === 'true_false' ? undefined : rawOpts,
          answer: String(values.answer).toUpperCase(),
          difficulty: Number(values.difficulty ?? 1),
        })
      }
      toast.success(res.message)
      setQuestionModal(false)
      setEditingQuestion(null)
      questionForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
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
      await load() // W12：刷新试卷列表，组卷后立即可见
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
    { title: '讲师', key: 'lecturer', width: 110,
      render: (_, c) => c.lecturer ?? <Text type="secondary">-</Text> },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) =>
        s === 'published'
          ? <Tag color="green">已发布</Tag>
          : s === 'archived' ? <Tag color="default">已归档</Tag>
            : <Tag>草稿</Tag>,
    },
    {
      title: '操作', width: 220,
      render: (_, c) => (
        <Space size={4}>
          <Button size="small" type="link" onClick={() => openCourseEdit(c)}>编辑</Button>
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
          <Button size="small" type="link" danger onClick={() => removeCourse(c)}>删除</Button>
        </Space>
      ),
    },
  ]

  const questionColumns: ColumnsType<ExamQuestionItem> = [
    { title: 'ID', dataIndex: 'id', width: 60 },
    {
      title: '课程', dataIndex: 'course_name', width: 110,
      render: (v: string | null) => v ?? <Text type="secondary">通用</Text>,
    },
    {
      title: '题型', dataIndex: 'question_type', width: 80,
      render: (t: string) => <Tag>{t === 'single' ? '单选' : t === 'multi' ? '多选' : '判断'}</Tag>,
    },
    { title: '题干', dataIndex: 'stem', ellipsis: true },
    {
      title: '选项', key: 'options', width: 160, ellipsis: true,
      render: (_, q) => (q.options ? q.options.join(' / ') : '-'),
    },
    {
      title: '答案', dataIndex: 'answer', width: 80,
      render: (v: string) => <Tag color="green">{v}</Tag>,
    },
    {
      title: '难度', dataIndex: 'difficulty', width: 70,
      render: (d: number) => (d === 3 ? <Tag color="red">难</Tag> : d === 2 ? <Tag color="orange">中</Tag> : <Tag>易</Tag>),
    },
    {
      title: '操作', key: 'actions', width: 120,
      render: (_, q) => (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => openQuestionEdit(q)}>编辑</Button>
          <Button size="small" type="link" danger onClick={() => removeQuestion(q)}>停用</Button>
        </Space>
      ),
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

  /* W11：培训计划列表（可修改/取消） */
  const planColumns: ColumnsType<TrainingPlanList> = [
    { title: '计划', dataIndex: 'title', width: 200 },
    { title: '课程', key: 'courses', width: 200,
      render: (_, p) => {
        // W13 反馈⑫：显示计划包含的全部课程
        const list = p.courses && p.courses.length > 0 ? p.courses : [p.course_name]
        return (
          <Space size={2} wrap>
            {list.map((name) => (
              <Tag key={name} color="blue" style={{ margin: 0 }}>{name}</Tag>
            ))}
          </Space>
        )
      } },
    { title: '日期', dataIndex: 'training_date', width: 110 },
    { title: '地点', dataIndex: 'location', width: 120,
      render: (v: string | null) => v ?? '-' },
    { title: '报名', key: 'enrolled', width: 90,
      render: (_, p) => `${p.enrolled}/${p.capacity}` },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) =>
        s === 'published' ? <Tag color="green">已发布</Tag>
          : s === 'cancelled' ? <Tag color="red">已取消</Tag>
            : s === 'done' ? <Tag>已结束</Tag> : <Tag>草稿</Tag>,
    },
    {
      title: '操作', key: 'actions', width: 200,
      render: (_, p) => (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => openPlanEdit(p)}>编辑</Button>
          {p.status === 'draft' && (
            <Button size="small" type="link" onClick={() => void publishPlanApi(p.id)}>发布</Button>
          )}
          {p.status === 'published' && (
            <Button size="small" type="link" onClick={() => void openEnrollments(p.id)}>报名管理</Button>
          )}
          <Button size="small" type="link" onClick={() => openPaperLink(p)}>挂考试</Button>
          <Button size="small" type="link" danger onClick={() => removePlan(p)}>删除</Button>
        </Space>
      ),
    },
  ]

  const publishPlanApi = async (planId: number) => {
    try {
      const res = await trainingApi.publishPlan(planId)
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '发布失败')
    }
  }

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
            { value: 'papers', label: '试卷' },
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
        <>
          <Card title={`课程（${courses.length}）`} style={{ marginBottom: 16 }}>
            <Table
              rowKey="id"
              size="small"
              columns={courseColumns}
              dataSource={courses}
              pagination={false}
              locale={{ emptyText: '还没有课程——点「新建课程」开始' }}
            />
          </Card>
          <Card title={`培训计划（${plans.length}）`}>
            <Table
              rowKey="id"
              size="small"
              columns={planColumns}
              dataSource={plans}
              pagination={false}
              locale={{ emptyText: '还没有培训计划——点「排培训计划」为已发布课程安排一次培训' }}
            />
          </Card>
        </>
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

      {/* W12 用户反馈④：试卷列表（随机组卷后可查看） */}
      {tab === 'papers' && (
        <Card title={`试卷（${papers.length} 份）`}>
          <Table
            rowKey="id"
            size="small"
            pagination={{ pageSize: 20 }}
            dataSource={papers}
            locale={{ emptyText: '还没有试卷——在「题库」页点「随机组卷」生成第一份试卷' }}
            columns={[
              { title: 'ID', dataIndex: 'id', width: 60 },
              { title: '试卷标题', dataIndex: 'title', width: 220 },
              { title: '课程', dataIndex: 'course_name', width: 140,
                render: (v: string | null) => v ?? '-' },
              { title: '题量', dataIndex: 'question_count', width: 80 },
              { title: 'seed', dataIndex: 'seed', width: 110,
                render: (v: number) => <Text code style={{ fontSize: 12 }}>{v}</Text> },
              { title: '生成时间', dataIndex: 'created_at', width: 160,
                render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '-') },
              {
                title: '操作', key: 'act', width: 100,
                render: (_, p: PaperListItem) => (
                  <Button
                    size="small" icon={<FileTextOutlined />}
                    onClick={async () => {
                      try {
                        const d = await trainingApi.getPaper(p.id)
                        setPaperDetail({ title: d.title, seed: d.seed, questions: d.questions })
                      } catch (e) {
                        toast.error(e instanceof Error ? e.message : '加载试卷失败')
                      }
                    }}
                  >
                    查看
                  </Button>
                ),
              },
            ]}
          />
        </Card>
      )}

      {/* 试卷明细 Modal */}
      <Modal
        title={paperDetail ? `试卷：${paperDetail.title}（seed=${paperDetail.seed}）` : '试卷'}
        open={paperDetail != null}
        onCancel={() => setPaperDetail(null)}
        footer={<Button onClick={() => setPaperDetail(null)}>关闭</Button>}
        width={720}
      >
        {paperDetail && (
          <div style={{ maxHeight: 480, overflowY: 'auto' }}>
            {paperDetail.questions.map((q, i) => (
              <div key={q.id} style={{ marginBottom: 14 }}>
                <div>
                  <Text strong>{i + 1}. [{q.question_type === 'single' ? '单选' : q.question_type === 'multi' ? '多选' : '判断'}]</Text>{' '}
                  <Text>{q.stem}</Text>
                </div>
                {q.options && (
                  <div style={{ paddingLeft: 20, color: '#595959', fontSize: 13 }}>
                    {q.options.map((o, j) => <div key={j}>{String.fromCharCode(65 + j)}. {o}</div>)}
                  </div>
                )}
                <div style={{ paddingLeft: 20 }}>
                  <Tag color="green">答案：{q.answer}</Tag>
                </div>
              </div>
            ))}
            {paperDetail.questions.length === 0 && (
              <Text type="secondary">试卷中的题目已被全部删除（快照仍在）。</Text>
            )}
          </div>
        )}
      </Modal>

      {/* 课程 Modal */}
      <Modal
        title={editingCourse ? `修改课程：${editingCourse.name}` : '新建课程'}
        open={courseModal}
        onCancel={() => { setCourseModal(false); setEditingCourse(null); courseForm.resetFields() }}
        onOk={() => courseForm.submit()}
        confirmLoading={busy}
        okText={editingCourse ? '保存' : '创建'}
      >
        <Form form={courseForm} layout="vertical" onFinish={createCourse}>
          <Space size={12}>
            <Form.Item name="code" label="编码" rules={[{ required: !editingCourse }]}
              extra={editingCourse ? '编码不可修改' : undefined}>
              <Input placeholder="SAFE-101" disabled={!!editingCourse} />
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
          {/* W13 反馈⑬：讲师与内容大纲（参照主流培训系统） */}
          <Form.Item name="lecturer" label="讲师（可选）">
            <Input placeholder="如：王建国 / 外聘讲师" maxLength={64} />
          </Form.Item>
          <Form.Item name="content_outline" label="课程内容/大纲（可选）"
            extra="建议按章节列出，如「1. 消防安全常识 2. 灭火器使用 …」">
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 计划 Modal */}
      <Modal
        title={editingPlan ? `修改计划：${editingPlan.title}` : '排培训计划'}
        open={planModal}
        onCancel={() => { setPlanModal(false); setEditingPlan(null); planForm.resetFields() }}
        onOk={() => planForm.submit()}
        confirmLoading={busy}
        okText={editingPlan ? '保存' : '创建'}
      >
        <Form form={planForm} layout="vertical" onFinish={createPlan}>
          {/* W13 反馈⑫：一个培训计划可包含多门课程 */}
          <Form.Item
            name={editingPlan ? 'course_id' : 'course_ids'}
            label={editingPlan ? '首课程' : '课程（可多选）'}
            rules={[{ required: !editingPlan }]}
            extra={editingPlan ? undefined : '一个计划可包含多门课程，按顺序学习'}
          >
            <Select
              mode={editingPlan ? undefined : 'multiple'}
              options={publishedCourses.map((c) => ({ value: c.id, label: c.name }))}
              placeholder="只能选择已发布课程"
              disabled={!!editingPlan}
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

      {/* W13 反馈⑫：计划挂接考试试卷 */}
      <Modal
        title={paperLinkPlan ? `为「${paperLinkPlan.title}」挂接考试试卷` : '挂接试卷'}
        open={paperLinkModal}
        onCancel={() => { setPaperLinkModal(false); setPaperLinkPlan(null) }}
        onOk={() => void savePaperLink()}
        confirmLoading={busy}
        okText="挂接"
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Text type="secondary">
            员工在「员工中心 → 培训工作台」对已报名计划点「开始考试」时，使用此试卷判分。
            试卷所属课程必须是该计划的课程之一。
          </Text>
          <Select
            style={{ width: '100%' }}
            placeholder="选择试卷"
            value={paperLinkId ?? undefined}
            onChange={(v) => setPaperLinkId(v)}
            options={papers.map((pp) => ({
              value: pp.id,
              label: `${pp.title}（${pp.question_count} 题${pp.course_name ? ` · ${pp.course_name}` : ''}）`,
            }))}
          />
        </Space>
      </Modal>

      {/* 题目录入 */}
      <Modal
        title={editingQuestion ? `修改题目 #${editingQuestion.id}` : '录入题目'}
        open={questionModal}
        onCancel={() => { setQuestionModal(false); setEditingQuestion(null); questionForm.resetFields() }}
        onOk={() => questionForm.submit()}
        confirmLoading={busy}
        okText={editingQuestion ? '保存' : '录入'}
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
