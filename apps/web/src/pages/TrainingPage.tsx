import { TrainingLearningCourseResources, TrainingLearningEnrollmentPanel, TrainingLearningPlanPolicyPanel } from '../components/TrainingLearningPanels'
import { useCurrentPage } from '../utils/use-current-page'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { ApiError, type CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess } from '../components/RoleAccess'
/**
 * 培训管理页：课程 → 计划 → 报名 → 题库 → 组卷。
 *
 * 易用性设计：
 * - 组卷配额用数字输入，留 0 表示"不限难度"；题量不足时
 *   后端的可读错误（差几题）直接透出，出题人立刻知道补什么
 * - 生成试卷展示 seed——同 seed 可复现同卷，申诉追溯有依据
 * - 报名/出勤/成绩一行内完成，HR 不用跳页
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Card, DatePicker, Form, Input, InputNumber, Radio, Segmented, Select, Space, Table, Tag, Typography,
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

import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

type TrainingPlan = TrainingPlanList

const { Text } = Typography

function trainingSaveError(error: unknown, fallback: string) {
  if (error instanceof ApiError && !['NETWORK_UNAVAILABLE', 'INCOMPLETE_RESPONSE', 'SERVICE_UNAVAILABLE'].includes(error.code)) {
    return error.message
  }
  return fallback
}

const KINDS = [
  { value: 'single', label: '单选题', hasOptions: true },
  { value: 'multi', label: '多选题', hasOptions: true },
  { value: 'true_false', label: '判断题', hasOptions: false },
]

export default function TrainingPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="training:write" read="training:read"><TrainingContent /></RoleAccessProvider>
}

const courseCategories = [
  { value: 'general', label: '通用' },
  { value: 'safety', label: '安全' },
  { value: 'skill', label: '技能' },
  { value: 'compliance', label: '合规' },
]

function TrainingContent() {
  const isCurrentPage = useCurrentPage()
  const access = useRoleAccess()
  const confirmations = useRoleConfirm()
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
  // W14 反馈⑧：手动创建固定试卷 + 试卷编辑
  const [paperManualModal, setPaperManualModal] = useState(false)
  const [paperEditModal, setPaperEditModal] = useState(false)
  const [editingPaper, setEditingPaper] = useState<PaperListItem | null>(null)
  const [editingPaperQuestions, setEditingPaperQuestions] = useState<ExamQuestionItem[]>([])
  const [manualForm] = Form.useForm()
  const [paperEditForm] = Form.useForm()
  const [enrollModal, setEnrollModal] = useState(false)
  // W13 反馈⑫：计划关联考试试卷
  const [paperLinkModal, setPaperLinkModal] = useState(false)
  const [paperLinkPlan, setPaperLinkPlan] = useState<TrainingPlanList | null>(null)
  const [paperLinkId, setPaperLinkId] = useState<number | null>(null)
  const [editingCourse, setEditingCourse] = useState<TrainingCourse | null>(null)
  const [editingPlan, setEditingPlan] = useState<TrainingPlan | null>(null)
  const [editingQuestion, setEditingQuestion] = useState<ExamQuestionItem | null>(null)
  const [enrollPlanId, setEnrollPlanId] = useState<number | null>(null)
  const historyRequest = useRef(0)
  const [examPerson, setExamPerson] = useState<TrainingEnrollment | null>(null)
  const [history, setHistory] = useState<Awaited<ReturnType<typeof trainingApi.examHistory>> | null>(null)
  const [retryReason, setRetryReason] = useState('')
  const [granting, setGranting] = useState(false)
  const [enrollments, setEnrollments] = useState<TrainingEnrollment[]>([])
  const [employees, setEmployees] = useState<StaffOption[]>([])
  const [courseForm] = Form.useForm()
  const [planForm] = Form.useForm()
  const [questionForm] = Form.useForm()
  const [paperForm] = Form.useForm()
  const [enrollForm] = Form.useForm()
  const { message: toast } = App.useApp()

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
    if (enrollModal && access.can() && !plans.find(plan => plan.id === enrollPlanId)?.approval_required && employees.length === 0) {
      loadStaffOptions('training').then(setEmployees).catch(() => { setEmployees([]); toast.error('人员名单未读完整，请关闭表单后重试。') })
    }
  }, [enrollModal, enrollPlanId, plans, employees.length, toast])

  /* ---- 课程 ---- */
  const createCourse = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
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
      toast.error(trainingSaveError(e, '暂时无法确认课程是否保存。请先核对课程记录，确认未保存后再试。'))
    } finally {
      setBusy(false)
    }
  }

  const publishCourse = (course: TrainingCourse) => {
    confirmations.confirm({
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
    if (!isCurrentPage()) return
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
          passing_score: Number(values.passing_score ?? 60), show_question_results: values.show_question_results === true,
          max_exam_attempts: values.max_exam_attempts !== undefined ? Number(values.max_exam_attempts) : undefined,
          approval_required: values.approval_required === true,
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
          passing_score: Number(values.passing_score ?? 60), show_question_results: values.show_question_results === true,
          max_exam_attempts: Number(values.max_exam_attempts ?? 1),
          approval_required: values.approval_required === true,
        })
      }
      toast.success(res.message)
      setPlanModal(false)
      setEditingPlan(null)
      planForm.resetFields()
      await load()
    } catch (e) {
      toast.error(trainingSaveError(e, '暂时无法确认培训计划是否保存。请先核对计划记录，确认未保存后再试。'))
    } finally {
      setBusy(false)
    }
  }

  /* ---- 报名管理 ---- */
  /* W13 反馈⑫：为计划关联考试试卷（员工端考试入口依据） */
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
      toast.error(e instanceof Error ? e.message : '关联失败')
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
    if (!isCurrentPage()) return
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
    confirmations.confirm({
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
    confirmations.confirm({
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
      passing_score: p.passing_score ?? 60, show_question_results: p.show_question_results === true,
      max_exam_attempts: p.max_exam_attempts ?? 1,
      approval_required: p.approval_required === true,
    })
    setPlanModal(true)
  }

  const removePlan = (p: TrainingPlan) => {
    confirmations.confirm({
      title: `取消培训计划「${p.title}」？`,
      content: '还有待审批报名时，请先处理申请。已有申请或报名记录的计划会标为已取消，历史记录保留。没有记录的计划会删除。',
      okText: '确认取消计划', okButtonProps: { danger: true }, cancelText: '保留计划',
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
    // W14 反馈⑨：判断题答案回填为布尔（answer 存 true/false 或 A/B 等历史值）
    let answerTf: boolean | undefined
    if (q.question_type === 'true_false') {
      const a = String(q.answer ?? '').toLowerCase()
      answerTf = ['true', 'a', '对', '正确', 'yes', 'y', 't'].includes(a)
    }
    questionForm.setFieldsValue({
      course_id: q.course_id ?? undefined, question_type: q.question_type,
      stem: q.stem,
      options_text: (q.options ?? []).join('\n'),
      answer: q.question_type === 'true_false' ? undefined : (q.answer ?? undefined),
      answer_tf: q.question_type === 'true_false' ? answerTf : undefined,
      difficulty: q.difficulty,
    })
    setQuestionModal(true)
  }

  const removeQuestion = (q: ExamQuestionItem) => {
    confirmations.confirm({
      title: '停用该题目？',
      content: '停用后不再进入新试卷；已有试卷保存时的内容不受影响。',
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
    if (!isCurrentPage()) return
    setBusy(true)
    try {
      const qtype = String(values.question_type)
      const rawOpts = String(values.options_text ?? '')
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean)
      // W14 反馈⑨：答案按题型生成——判断题 true/false，单选/多选字母
      let answer: string
      if (qtype === 'true_false') {
        answer = values.answer_tf === true || values.answer_tf === 'true' ? 'true' : 'false'
      } else {
        answer = String(values.answer ?? '').toUpperCase()
      }
      let res: { message: string }
      if (editingQuestion) {
        res = await trainingApi.updateQuestion(editingQuestion.id, {
          course_id: values.course_id ? Number(values.course_id) : null,
          question_type: qtype,
          stem: String(values.stem),
          options: qtype === 'true_false' ? undefined : rawOpts,
          answer,
          difficulty: Number(values.difficulty ?? 1),
        })
      } else {
        res = await trainingApi.createQuestion({
          course_id: values.course_id ? Number(values.course_id) : null,
          question_type: qtype,
          stem: String(values.stem),
          options: qtype === 'true_false' ? undefined : rawOpts,
          answer,
          difficulty: Number(values.difficulty ?? 1),
        })
      }
      toast.success(res.message)
      setQuestionModal(false)
      setEditingQuestion(null)
      questionForm.resetFields()
      await load()
    } catch (e) {
      toast.error(trainingSaveError(e, '暂时无法确认题目是否保存。请先核对题库记录，确认未保存后再试。'))
    } finally {
      setBusy(false)
    }
  }

  /* ---- 组卷 ---- */
  const generatePaper = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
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

  /* ---- W14 反馈⑧：手动创建固定试卷 ---- */
  const createManualPaper = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
    setBusy(true)
    try {
      const ids = (values.question_ids as { value: number }[] | undefined ?? [])
        .map((x) => Number(x.value))
      if (ids.length === 0) {
        toast.warning('请至少选择 1 道题')
        return
      }
      const res = await trainingApi.createPaperManual({
        course_id: Number(values.course_id),
        title: String(values.title),
        question_ids: ids,
      })
      toast.success(res.message)
      setPaperManualModal(false)
      manualForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  /* ---- W14 反馈⑧：编辑试卷（随机卷也可编辑） ---- */
  const openPaperEdit = async (p: PaperListItem) => {
    setEditingPaper(p)
    paperEditForm.setFieldsValue({ title: p.title })
    try {
      const d = await trainingApi.getPaper(p.id)
      setEditingPaperQuestions(d.questions)
      paperEditForm.setFieldsValue({
        question_ids: d.questions.map((q) => ({ value: q.id, label: `#${q.id} ${q.stem.slice(0, 30)}` })),
      })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '加载试卷失败')
    }
    setPaperEditModal(true)
  }

  const savePaperEdit = async () => {
    if (!editingPaper) return
    setBusy(true)
    try {
      const values = await paperEditForm.validateFields().catch(() => null)
      if (!values || !isCurrentPage()) return
      const ids = (values.question_ids as { value: number }[] | undefined ?? [])
        .map((x) => Number(x.value))
      if (ids.length === 0) {
        toast.warning('试卷至少保留 1 道题')
        return
      }
      const res = await trainingApi.updatePaper(editingPaper.id, {
        title: String(values.title),
        question_ids: ids,
      })
      toast.success(res.message)
      setPaperEditModal(false)
      setEditingPaper(null)
      setEditingPaperQuestions([])
      await load()
    } catch (e) {
      toast.error(trainingSaveError(e, '暂时无法确认试卷修改是否保存。请先核对试卷内容，确认未保存后再试。'))
    } finally {
      setBusy(false)
    }
  }

  const courseColumns: ColumnsType<TrainingCourse> = [
    { title: '编码', dataIndex: 'code', width: 100 },
    { title: '名称', dataIndex: 'name', width: 180 },
    { title: '分类', dataIndex: 'category', width: 100,
      render: (value: string) => courseCategories.find(item => item.value === value)?.label ?? (value || '未填写') },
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
          <RoleButton size="small" type="link" onClick={() => openCourseEdit(c)}>编辑</RoleButton>
          {c.status === 'draft' && (
            <RoleButton size="small" onClick={() => publishCourse(c)}>发布</RoleButton>
          )}
          {c.status === 'published' && (
            <RoleButton size="small" onClick={() => {
              setTab('plans')
              void openEnrollments(c.id)
            }}>
              报名管理
            </RoleButton>
          )}
          <RoleButton size="small" type="link" danger onClick={() => removeCourse(c)}>删除</RoleButton>
        </Space>
      ),
    },
  ]

  const questionColumns: ColumnsType<ExamQuestionItem> = [
    { title: '编号', dataIndex: 'id', width: 60 },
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
      title: '答案', dataIndex: 'answer', width: 90,
      render: (v: string, q: ExamQuestionItem) => {
        if (q.question_type === 'true_false') {
          const a = String(v ?? '').toLowerCase()
          const isTrue = ['true', 'a', '对', '正确', 'yes', 'y', 't'].includes(a)
          return <Tag color={isTrue ? 'green' : 'red'}>{isTrue ? '正确' : '错误'}</Tag>
        }
        return <Tag color="green">{v}</Tag>
      },
    },
    {
      title: '难度', dataIndex: 'difficulty', width: 70,
      render: (d: number) => (d === 3 ? <Tag color="red">难</Tag> : d === 2 ? <Tag color="orange">中</Tag> : <Tag>易</Tag>),
    },
    {
      title: '操作', key: 'actions', width: 120,
      render: (_, q) => (
        <Space size={0}>
          <RoleButton size="small" type="link" onClick={() => openQuestionEdit(q)}>编辑</RoleButton>
          <RoleButton size="small" type="link" danger onClick={() => removeQuestion(q)}>停用</RoleButton>
        </Space>
      ),
    },
  ]

  async function openHistory(person: TrainingEnrollment) {
    const id = ++historyRequest.current
    setExamPerson(person); setHistory(null); setRetryReason('')
    try {
      const result = await trainingApi.examHistory(person.enrollment_id)
      if (isCurrentPage() && id === historyRequest.current) setHistory(result)
    } catch (e) {
      if (isCurrentPage() && id === historyRequest.current) {
        setExamPerson(null)
        toast.error(e instanceof Error ? e.message : '未能读取考试记录，请重试。')
      }
    }
  }

  async function grantRetry() {
    if (!examPerson || !history?.attempts[0] || !retryReason.trim() || granting || !access.can()) return
    const id = historyRequest.current
    setGranting(true)
    try {
      const result = await trainingApi.addExamRetry(examPerson.enrollment_id, history.attempts[0].attempt_id, retryReason.trim())
      if (isCurrentPage() && id === historyRequest.current) { toast.success(result.message); await openHistory(examPerson) }
    } catch (e) {
      if (isCurrentPage() && id === historyRequest.current) toast.error(e instanceof Error ? e.message : '未能登记，请重新查看考试记录。')
    } finally { if (isCurrentPage()) setGranting(false) }
  }

  const enrollColumns: ColumnsType<TrainingEnrollment> = [
    { title: '工号', dataIndex: 'employee_no', width: 90 },
    { title: '姓名', dataIndex: 'employee_name', width: 100 },
    { title: '成绩', dataIndex: 'score', width: 70,
      render: (v: number | null) => (v == null ? '-' : v) },
    {
      title: '操作', width: 220,
      render: (_, e) => (
        <Space size={4}>
          <RoleButton permission="training:read" size="small" onClick={() => void openHistory(e)}>考试记录</RoleButton>
          <RoleButton size="small" onClick={() => recordResult(e.enrollment_id, 'attended')}>出勤</RoleButton>
          <RoleButton size="small" type="primary" onClick={() => recordResult(e.enrollment_id, 'completed')}>完成+成绩</RoleButton>
          <RoleButton size="small" danger onClick={() => recordResult(e.enrollment_id, 'absent')}>缺勤</RoleButton>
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
    { title: '报名方式', key: 'approval', render: (_, p) => p.approval_required ? '提交申请，审批通过后报名' : '直接报名' },
    { title: '计划名额', dataIndex: 'capacity', width: 90 },
    { title: '可管理人员的报名情况', key: 'enrolled', width: 180,
      render: (_, p) => <span>已报名{p.enrolled}人，审批中预留{p.reserved_count ?? 0}人</span> },
    { title: '考试', key: 'exam', width: 160,
      render: (_, p) => {
        const paper = p.exam_paper
        if (!paper) return <Text type="secondary">未挂卷</Text>
        const n = p.max_exam_attempts ?? 1
        return (
          <Space size={4} wrap>
            <Tag color="blue" style={{ margin: 0 }}>{paper.paper_title}</Tag>
            <Tag style={{ margin: 0 }} color={n === 0 ? 'default' : 'geekblue'}>
              {n === 0 ? '不限次数' : `限考 ${n} 次`}
            </Tag>
          </Space>
        )
      } },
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
          <RoleButton size="small" type="link" onClick={() => openPlanEdit(p)}>编辑</RoleButton>
          {p.status === 'draft' && (
            <RoleButton size="small" type="link" onClick={() => void publishPlanApi(p.id)}>发布</RoleButton>
          )}
          {p.status === 'published' && (
            <RoleButton permission="training:read" size="small" type="link" onClick={() => void openEnrollments(p.id)}>报名管理</RoleButton>
          )}
          <RoleButton size="small" type="link" onClick={() => openPaperLink(p)}>挂考试</RoleButton>
          <RoleButton size="small" type="link" danger onClick={() => removePlan(p)}>删除</RoleButton>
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
        description="先建课程，再安排培训、报名和记录结果。可从题库按题型和难度抽题组卷，保存后的试卷可查看和核对。"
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
            <RoleButton icon={<PlusOutlined />} onClick={() => setCourseModal(true)}>新建课程</RoleButton>
            <RoleButton
              icon={<PlusOutlined />}
              disabled={publishedCourses.length === 0}
              onClick={() => setPlanModal(true)}
            >
              排培训计划
            </RoleButton>
          </>
        )}
        {tab === 'questions' && (
          <>
            <RoleButton icon={<PlusOutlined />} onClick={() => setQuestionModal(true)}>录入题目</RoleButton>
            <RoleButton
              icon={<FileTextOutlined />}
              disabled={questions.length === 0}
              onClick={() => setPaperModal(true)}
            >
              随机组卷
            </RoleButton>
          </>
        )}
        {tab === 'papers' && (
          <>
            <RoleButton
              icon={<PlusOutlined />}
              disabled={questions.length === 0}
              onClick={() => {
                manualForm.resetFields()
                setPaperManualModal(true)
              }}
            >
              新建固定试卷
            </RoleButton>
            <RoleButton
              icon={<FileTextOutlined />}
              disabled={questions.length === 0}
              onClick={() => setPaperModal(true)}
            >
              随机组卷
            </RoleButton>
          </>
        )}
        <RoleButton permission="training:read" icon={<ReloadOutlined />} onClick={load} />
      </Space>

      {tab === 'plans' && (
        <>
          <Card title={`课程（${courses.length}）`} style={{ marginBottom: 16 }}>
            <Table
              rowKey="id"
              size="small"
              columns={courseColumns}
              expandable={{ expandedRowRender: course => <TrainingLearningCourseResources courseId={course.id} /> }}
              dataSource={courses}
              pagination={false}
              locale={{ emptyText: '暂无课程' }}
            />
          </Card>
          <Card title={`培训计划（${plans.length}）`}>
            <Table
              rowKey="id"
              size="small"
              columns={planColumns}
              expandable={{ expandedRowRender: plan => <TrainingLearningPlanPolicyPanel planId={plan.id} /> }}
              dataSource={plans}
              pagination={false}
              locale={{ emptyText: '暂无培训计划' }}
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

      {/* W12 用户反馈④ + W14 反馈⑧：试卷列表（查看/编辑，手动卷+随机卷） */}
      {tab === 'papers' && (
        <Card title={`试卷（${papers.length} 份）`}>
          <Table
            rowKey="id"
            size="small"
            pagination={{ pageSize: 20 }}
            dataSource={papers}
            locale={{ emptyText: '暂无试卷' }}
            columns={[
              { title: '编号', dataIndex: 'id', width: 60 },
              { title: '试卷标题', dataIndex: 'title', width: 200 },
              { title: '课程', dataIndex: 'course_name', width: 120,
                render: (v: string | null) => v ?? '-' },
              { title: '来源', dataIndex: 'source', width: 90,
                render: (v: string | undefined) => v === 'manual'
                  ? <Tag color="purple">手动创建</Tag>
                  : <Tag color="blue">随机组卷</Tag> },
              { title: '题量', dataIndex: 'question_count', width: 70 },
              { title: '生成时间', dataIndex: 'created_at', width: 150,
                render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '-') },
              {
                title: '操作', key: 'act', width: 190,
                render: (_, p: PaperListItem) => (
                  <Space size={0}>
                    <RoleButton permission="training:read"
                      size="small" type="link"
                      icon={<FileTextOutlined />}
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
                    </RoleButton>
                    <RoleButton size="small" type="link" onClick={() => void openPaperEdit(p)}>
                      编辑
                    </RoleButton>
                  </Space>
                ),
              },
            ]}
          />
        </Card>
      )}

      {/* 试卷明细 Modal */}
      <RoleModal permission="training:read"
        title={paperDetail ? `试卷：${paperDetail.title}（组卷参考号：${paperDetail.seed}）` : '试卷'}
        open={paperDetail != null}
        onCancel={() => setPaperDetail(null)}
        footer={<RoleButton permission="training:read" onClick={() => setPaperDetail(null)}>关闭</RoleButton>}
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
              <Text type="secondary">试卷中的题目已被全部删除（保存时的内容仍在）。</Text>
            )}
          </div>
        )}
      </RoleModal>

      {/* 课程 Modal */}
      <RoleModal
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
              options={courseCategories}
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
      </RoleModal>

      {/* 计划 Modal */}
      <RoleModal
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
          <Form.Item name="approval_required" label="员工报名方式" initialValue={false}
            extra="需要审批时，员工提交申请即预留名额；驳回或撤回后释放。审批通过后才正式报名并可参加考试。">
            <Radio.Group options={[{ value: false, label: '直接报名' }, { value: true, label: '需要审批' }]} />
          </Form.Item>
          <Space size={12}>
            <Form.Item name="location" label="地点">
              <Input placeholder="如 3号会议室" />
            </Form.Item>
            <Form.Item name="capacity" label="名额" initialValue={50}>
              <InputNumber min={1} max={1000} style={{ width: 100 }} />
            </Form.Item>
            <Form.Item name="passing_score" label="及格线（满分 100 分）" initialValue={60} rules={[{ required: true, message: '请填写及格线' }]}>
              <InputNumber min={0} max={100} precision={0} />
            </Form.Item>
            {/* W14 反馈⑩：允许考试次数 */}
            <Form.Item
              name="max_exam_attempts"
              label="允许考试次数"
              initialValue={1}
              tooltip="关联试卷后，每位员工最多可交卷的次数；0 = 不限次数"
              rules={[{ required: true, message: '请填写考试次数' }]}
            >
              <InputNumber min={0} max={100} style={{ width: 90 }} />
            </Form.Item>
          </Space>
          <Form.Item name="show_question_results" label="员工交卷后可查看" initialValue={false}>
            <Radio.Group options={[{value: false, label: '总分和通过结果'}, {value: true, label: '总分、通过结果和每题对错'}]} />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* W13 反馈⑫：计划关联考试试卷 */}
      <RoleModal
        title={paperLinkPlan ? `为「${paperLinkPlan.title}」关联考试试卷` : '关联试卷'}
        open={paperLinkModal}
        onCancel={() => { setPaperLinkModal(false); setPaperLinkPlan(null) }}
        onOk={() => void savePaperLink()}
        confirmLoading={busy}
        okText="关联"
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
      </RoleModal>

      {/* 题目录入 */}
      <RoleModal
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
                <Alert type="info" showIcon message="判断题选项固定为「正确 / 错误」" style={{ marginBottom: 16 }} />
              ) : null
            }
          </Form.Item>
          {/* W14 反馈⑨：答案控件按题型切换——判断题二选一，选择题填字母 */}
          <Form.Item noStyle shouldUpdate={(prev, cur) => prev.question_type !== cur.question_type}>
            {({ getFieldValue }) => {
              const t = getFieldValue('question_type')
              if (t === 'true_false') {
                return (
                  <Form.Item name="answer_tf" label="正确答案" rules={[{ required: true, message: '请选择正确答案' }]}>
                    <Radio.Group
                      options={[
                        { value: true, label: '✓ 正确' },
                        { value: false, label: '✗ 错误' },
                      ]}
                      optionType="button"
                      buttonStyle="solid"
                    />
                  </Form.Item>
                )
              }
              return (
                <Form.Item
                  name="answer"
                  label={t === 'multi' ? '正确答案（多个字母，如 ABD）' : '正确答案（单个字母）'}
                  rules={[
                    { required: true, message: '请填写正确答案' },
                    { pattern: t === 'multi' ? /^[A-Ha-h]{2,8}$/ : /^[A-Ha-h]$/, message: t === 'multi' ? '2 个以上字母，如 AB' : '单个字母，如 A' },
                  ]}
                  extra="字母与上方选项顺序对应（第一行=A，第二行=B…）"
                >
                  <Input placeholder={t === 'multi' ? '如 ABD' : '如 A'} style={{ width: 160 }} maxLength={8} />
                </Form.Item>
              )
            }}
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
          <Form.Item name="course_id" label="关联课程（可选）">
            <Select
              allowClear
              options={courses.map((c) => ({ value: c.id, label: c.name }))}
            />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* 组卷 */}
      <RoleModal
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
      </RoleModal>

      {/* W14 反馈⑧：手动创建固定试卷（自选题单） */}
      <RoleModal
        title="新建固定试卷（自选题目）"
        open={paperManualModal}
        onCancel={() => setPaperManualModal(false)}
        onOk={() => manualForm.submit()}
        confirmLoading={busy}
        okText="创建试卷"
        width={640}
        destroyOnClose
      >
        <Form form={manualForm} layout="vertical" onFinish={createManualPaper}>
          <Form.Item name="course_id" label="所属课程" rules={[{ required: true, message: '请选择课程' }]}>
            <Select options={courses.map((c) => ({ value: c.id, label: c.name }))} />
          </Form.Item>
          <Form.Item name="title" label="试卷标题" rules={[{ required: true, message: '请输入试卷标题' }]}>
            <Input placeholder="如 安全培训结业卷（固定）" />
          </Form.Item>
          <Form.Item
            name="question_ids"
            label="选择题目（按所选顺序组成试卷，可搜索）"
            rules={[{ required: true, message: '请选择至少 1 道题' }]}
          >
            <Select
              mode="multiple"
              placeholder="按顺序点选题目"
              optionFilterProp="label"
              options={questions.map((q) => ({
                value: q.id,
                label: `#${q.id} [${q.question_type === 'single' ? '单选' : q.question_type === 'multi' ? '多选' : '判断'}] ${q.stem.slice(0, 40)}`,
              }))}
            />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* W14 反馈⑧：编辑试卷（改标题/换题，随机卷也可编辑） */}
      <RoleModal
        title={editingPaper ? `编辑试卷：${editingPaper.title}` : '编辑试卷'}
        open={paperEditModal}
        onCancel={() => { setPaperEditModal(false); setEditingPaper(null) }}
        onOk={() => void savePaperEdit()}
        confirmLoading={busy}
        okText="保存"
        width={640}
        destroyOnClose
      >
        <Form form={paperEditForm} layout="vertical">
          <Form.Item name="title" label="试卷标题" rules={[{ required: true, message: '请输入试卷标题' }]}>
            <Input />
          </Form.Item>
          <Form.Item
            name="question_ids"
            label="试卷题目（可增删/重选，按所选顺序组成试卷）"
            rules={[{ required: true, message: '请保留至少 1 道题' }]}
            extra={`当前共 ${editingPaperQuestions.length} 题`}
          >
            <Select
              mode="multiple"
              placeholder="点选要保留/新增的题目"
              optionFilterProp="label"
              options={questions.map((q) => ({
                value: q.id,
                label: `#${q.id} [${q.question_type === 'single' ? '单选' : q.question_type === 'multi' ? '多选' : '判断'}] ${q.stem.slice(0, 40)}`,
              }))}
            />
          </Form.Item>
        </Form>
      </RoleModal>

      <RoleModal permission="training:read" title={examPerson?.employee_name + '的考试记录'} open={!!examPerson}
        onCancel={() => { historyRequest.current++; setExamPerson(null) }} footer={null}>
        {!history ? '正在读取考试记录…' : <>
          {history.attempts.length === 0 ? <p>还没有交卷记录。</p> : history.attempts.map(item =>
            <p key={item.attempt_id}>{new Date(item.submitted_at).toLocaleString('zh-CN')} · {item.score} 分 ·
              {item.passed == null ? '当时未记录及格线' : item.passed ? '已通过' : '未通过'}</p>)}
          <p>剩余考试次数：{history.attempts_left ?? '不限'}</p>
          {access.can() && !history.exam_passed && history.attempts_left === 0 && history.attempts[0]?.passed === false && <>
            <Input.TextArea aria-label="增加补考机会的原因" placeholder="填写增加补考机会的原因" value={retryReason}
              maxLength={300} onChange={e => setRetryReason(e.target.value)} />
            <RoleButton loading={granting} disabled={!retryReason.trim()} onClick={() => void grantRetry()}>增加一次补考机会</RoleButton>
          </>}
        </>}
      </RoleModal>
      {/* 报名管理 */}
      <RoleModal permission="training:read"
        title="报名与培训记录"
        open={enrollModal}
        onCancel={() => setEnrollModal(false)}
        footer={null}
        width={640}
      >
        {plans.find(plan => plan.id === enrollPlanId)?.approval_required && <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="这个计划需要审批，请由员工在培训目录提交申请。审批通过后会正式报名，不能在这里直接代报名。" />}
        {access.can() && !plans.find(plan => plan.id === enrollPlanId)?.approval_required && <Form form={enrollForm} layout="inline" onFinish={enrollEmployee} style={{ marginBottom: 12 }}>
          <Form.Item name="employee_id" rules={[{ required: true, message: '选员工' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              style={{ width: 220 }}
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
              placeholder="选择员工报名"
            />
          </Form.Item>
          <RoleButton type="primary" htmlType="submit" loading={busy}>报名</RoleButton>
        </Form>}
        <Table
          rowKey="enrollment_id"
          size="small"
          columns={enrollColumns}
          expandable={{ expandedRowRender: record => <TrainingLearningEnrollmentPanel enrollmentId={record.enrollment_id} /> }}
          dataSource={enrollments}
          pagination={false}
          locale={{ emptyText: '还没有人报名' }}
        />
      </RoleModal>
    </div>
  )
}
