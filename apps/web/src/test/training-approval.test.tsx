import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import { portalApi, type TrainingCatalogItem } from '../api/portal'
import { trainingApi, type TrainingPlanList } from '../api/training'
import PortalPage from '../pages/PortalPage'
import TrainingPage from '../pages/TrainingPage'

configure({ asyncUtilTimeout: 90000 })
const user = (permissions = ['portal:access']): CurrentUser => ({ user_id: 3, employee_id: 3, username: '合成培训员工', roles: ['configured'], permissions })
const item = (changes: Partial<TrainingCatalogItem> = {}): TrainingCatalogItem => ({ plan_id: 18, title: '合成审批培训', course_name: '合成课程', description: null,
  training_date: '2026-12-20', location: '合成教室', duration_hours: '2.00', capacity: 10, enrolled: 2, seats_left: 5,
  enrolled_by_me: false, approval_required: true, reservation_status: null, ...changes })
const plan = (changes: Partial<TrainingPlanList> = {}): TrainingPlanList => ({ id: 18, course_id: 7, course_name: '合成课程', title: '合成计划',
  training_date: '2026-12-20', location: '合成教室', capacity: 10, enrolled: 2, reserved_count: 3, approval_required: false, status: 'published', ...changes })
const wrap = (children: React.ReactNode) => <ConfigProvider locale={zhCN}><App>{children}</App></ConfigProvider>
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async path => path.includes('/attendance/summary') ? {
    period: '2026-12', summary: { worked_days: 0, absent_days: 0, missing_punch_days: 0, late_minutes: 0, early_leave_minutes: 0, ot_hours: 0 }, days: [],
  } as never : path.includes('/my/requests/page?') ? { total: 0, page: 1, page_size: 50, items: [] } as never
    : path.includes('/capabilities') ? { items: [] } as never : [] as never)
  vi.spyOn(api, 'post').mockResolvedValue({ message: '已保存' } as never)
  vi.spyOn(portalApi, 'trainingCatalog').mockResolvedValue([item()])
  vi.spyOn(portalApi, 'selfEnroll').mockResolvedValue({ enrollment_id: 19, message: '已报名' })
  vi.spyOn(portalApi, 'createRequest').mockResolvedValue({ instance_id: 28, status: 'pending', message: '已提交申请并预留名额' })
  vi.spyOn(portalApi, 'getMyExam').mockResolvedValue({ plan_id: 18, plan_title: '合成审批培训', paper_id: 9, paper_title: '合成考试',
    question_count: 0, questions: [], passing_score: 60, extra_attempts: 0, exam_passed: false, last_attempt: null, max_exam_attempts: 1, attempts_left: 1 })
  vi.spyOn(trainingApi, 'listCourses').mockResolvedValue([{ id: 7, code: 'SAMPLE', name: '合成课程', category: 'general', duration_hours: '2', status: 'published', description: null }])
  vi.spyOn(trainingApi, 'listQuestions').mockResolvedValue([])
  vi.spyOn(trainingApi, 'listPapers').mockResolvedValue([])
  vi.spyOn(trainingApi, 'listPlans').mockResolvedValue([plan()])
  vi.spyOn(trainingApi, 'updatePlan').mockResolvedValue({ plan_id: 18, message: '已保存计划' })
  vi.spyOn(trainingApi, 'listEnrollments').mockResolvedValue([{ enrollment_id: 19, employee_id: 3, employee_no: 'E003', employee_name: '合成已报名员工', status: 'enrolled', score: null }])
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })
async function portal() {
  render(wrap(<PortalPage user={user()} />))
  fireEvent.click(await screen.findByRole('tab', { name: '培训工作台' }))
  await screen.findByText('合成审批培训')
}
async function management(permissions = ['training:read', 'training:write']) {
  render(wrap(<TrainingPage user={user(permissions)} />))
  return (await screen.findByText('合成计划')).closest('tr')!
}

const paperQuestions = [
  { id: 701, course_id: 7, question_type: 'single', stem: '从哪个入口查看合成工资条？', options: ['员工中心', '角色权限'], difficulty: 1 },
  { id: 702, course_id: 7, question_type: 'true_false', stem: '合成培训签到后可以查看记录。', options: null, difficulty: 1 },
]

it('新建固定试卷按题型和题干选题，按选择顺序提交原题目编号', async () => {
  vi.mocked(trainingApi.listQuestions).mockResolvedValue(paperQuestions)
  const create = vi.spyOn(trainingApi, 'createPaperManual').mockResolvedValue({ paper_id: 90, question_count: 2, message: '已保存' })
  await management()
  fireEvent.click(screen.getByText('试卷', { selector: '.ant-segmented-item-label' }))
  fireEvent.click(await screen.findByRole('button', { name: /新建固定试卷$/ }))
  const form = within(await screen.findByRole('dialog', { name: '新建固定试卷（自选题目）' }))
  fireEvent.mouseDown(form.getByRole('combobox', { name: '所属课程' }))
  fireEvent.click(await screen.findByText('合成课程', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(form.getByRole('textbox', { name: '试卷标题' }), { target: { value: '合成固定试卷' } })
  fireEvent.mouseDown(form.getByRole('combobox', { name: /选择题目/ }))
  const judgment = await screen.findByText('判断题 · 合成培训签到后可以查看记录。', { selector: '.ant-select-item-option-content' })
  expect(screen.queryByText(/#70[12]/)).not.toBeInTheDocument()
  fireEvent.click(judgment)
  fireEvent.click(await screen.findByText('单选题 · 从哪个入口查看合成工资条？', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(form.getByRole('button', { name: '创建试卷' }))
  await waitFor(() => expect(create).toHaveBeenCalledWith({ course_id: 7, title: '合成固定试卷', question_ids: [702, 701] }))
})

it('编辑试卷按题型和题干回显原题，增选后保留原题顺序', async () => {
  vi.mocked(trainingApi.listQuestions).mockResolvedValue(paperQuestions)
  vi.mocked(trainingApi.listPapers).mockResolvedValue([{
    id: 90, title: '合成已有试卷', course_id: 7, course_name: '合成课程',
    question_count: 1, seed: 0, source: 'manual', created_at: null,
  }])
  vi.spyOn(trainingApi, 'getPaper').mockResolvedValue({
    paper_id: 90, title: '合成已有试卷', seed: 0, question_count: 1, questions: [paperQuestions[0]!],
  })
  const update = vi.spyOn(trainingApi, 'updatePaper').mockResolvedValue({ paper_id: 90, question_count: 2, message: '已保存' })
  await management()
  fireEvent.click(screen.getByText('试卷', { selector: '.ant-segmented-item-label' }))
  const paperRow = within(await screen.findByRole('row', { name: /合成已有试卷/ }))
  fireEvent.click(paperRow.getByRole('button', { name: '编辑' }))
  const form = within(await screen.findByRole('dialog', { name: '编辑试卷：合成已有试卷' }))
  await waitFor(() => expect(form.getByText('单选题 · 从哪个入口查看合成工资条？')).toBeVisible(), { timeout: 15000, interval: 120 })
  expect(form.queryByText(/#701/)).not.toBeInTheDocument()
  fireEvent.mouseDown(form.getByRole('combobox', { name: /试卷题目/ }))
  fireEvent.click(await screen.findByText('判断题 · 合成培训签到后可以查看记录。', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(form.getByRole('button', { name: /^保\s*存$/ }))
  await waitFor(() => expect(update).toHaveBeenCalledWith(90, { title: '合成已有试卷', question_ids: [701, 702] }))
})

it('HR新建计划默认直接报名，明确选择后才需要审批', async () => {
  await management(); fireEvent.click(screen.getByRole('button', { name: /排培训计划/ }))
  expect(await screen.findByRole('radio', { name: '直接报名' })).toBeChecked()
  expect(screen.getByRole('radio', { name: '需要审批' })).not.toBeChecked()
  expect(screen.getByText(/提交申请即预留名额/)).toBeInTheDocument()
})

it('HR修改计划明确保存审批方式，旧计划仍显示直接报名', async () => {
  const row = await management()
  expect(within(row).getByText('直接报名')).toBeInTheDocument()
  fireEvent.click(within(row).getByRole('button', { name: '编辑' }))
  expect(await screen.findByRole('radio', { name: '直接报名' })).toBeChecked()
  fireEvent.click(screen.getByRole('radio', { name: '需要审批' }))
  fireEvent.click(screen.getByRole('button', { name: /^保\s*存$/ }))
  await waitFor(() => expect(trainingApi.updatePlan).toHaveBeenCalledWith(18, expect.objectContaining({ approval_required: true })))
})

it('培训计划保存失败时保留表单，重试时显示具体原因', async () => {
  const reason = '还有待审批的报名，请先处理这些申请，再更改报名方式。'
  const fallback = '暂时无法确认培训计划是否保存。请先核对计划记录，确认未保存后再试。'
  const updatePlan = vi.mocked(trainingApi.updatePlan)
  updatePlan.mockRejectedValueOnce(new ApiError(0, {
    code: 'NETWORK_UNAVAILABLE', message: '暂时无法确认操作结果。请先刷新并查看记录，确认操作尚未完成后再试。',
  })).mockRejectedValueOnce(new ApiError(409, {
    code: 'TRAINING_RESERVATION_CONFLICT', message: reason,
  }))
  const row = await management()
  fireEvent.click(within(row).getByRole('button', { name: '编辑' }))
  const dialog = await screen.findByRole('dialog', { name: '修改计划：合成计划' })
  const form = within(dialog)
  const title = '调整后的培训计划'
  fireEvent.change(form.getByLabelText('计划标题'), { target: { value: title } })
  fireEvent.click(form.getByRole('radio', { name: '需要审批' }))
  fireEvent.click(form.getByRole('button', { name: /^保\s*存$/ }))
  expect(await screen.findByText(fallback)).toBeVisible()
  expect(dialog).toBeVisible()
  expect(form.getByLabelText('计划标题')).toHaveValue(title)

  fireEvent.click(form.getByRole('button', { name: /^保\s*存$/ }))
  expect(await screen.findByText(reason)).toBeVisible()
  expect(updatePlan).toHaveBeenCalledTimes(2)
  expect(updatePlan).toHaveBeenNthCalledWith(2, 18, expect.objectContaining({ title, approval_required: true }))
  expect(dialog).toBeVisible()
  expect(form.getByLabelText('计划标题')).toHaveValue(title)
})

it('HR只读角色可看范围内报名与预留人数，不显示计划编辑操作', async () => {
  const row = await management(['training:read'])
  expect(within(row).getByText('已报名2人，审批中预留3人')).toBeInTheDocument()
  expect(screen.getByText('可管理人员的报名情况')).toBeInTheDocument()
  expect(within(row).queryByRole('button', { name: '编辑' })).not.toBeInTheDocument()
  expect(trainingApi.updatePlan).not.toHaveBeenCalled()
})

it('需要审批的计划保留报名历史，说明由员工申请且不读取代报名人员名单', async () => {
  vi.mocked(trainingApi.listPlans).mockResolvedValue([plan({ approval_required: true })])
  const row = await management(); fireEvent.click(within(row).getByRole('button', { name: '报名管理' }))
  await screen.findByText('合成已报名员工')
  expect(screen.getByText(/不能在这里直接代报名/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^报\s*名$/ })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('staff-options'))).toBe(false)
})

it('员工已预留名额时只显示审批进度入口，不直接报名或预取考试', async () => {
  vi.mocked(portalApi.trainingCatalog).mockResolvedValue([item({ reservation_status: 'held', seats_left: 0 })])
  await portal(); expect(screen.getByText('审批中，已预留名额')).toBeInTheDocument()
  expect(screen.getByText(/剩余名额 0\/10/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '申请参加' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '开始考试' })).not.toBeInTheDocument()
  expect(portalApi.selfEnroll).not.toHaveBeenCalled(); expect(portalApi.getMyExam).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: '到我的申请查看' }))
  expect(screen.getByRole('tab', { name: '我的申请' })).toHaveAttribute('aria-selected', 'true')
})

it('员工从目录申请培训，只传所选计划和说明；提交失败可用同一编号重试', async () => {
  vi.mocked(portalApi.createRequest).mockRejectedValueOnce(new Error('暂时未能提交，请重试'))
  await portal(); expect(screen.getByText(/剩余名额 5\/10/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '申请参加' }))
  fireEvent.change(await screen.findByLabelText('说明（可选）'), { target: { value: '希望学习这门课程' } })
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await screen.findByText('暂时未能提交，请重试')
  expect(screen.getByRole('dialog', { name: '发起申请' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^提\s*交$/ }))
  await waitFor(() => expect(portalApi.createRequest).toHaveBeenCalledTimes(2))
  const [first] = vi.mocked(portalApi.createRequest).mock.calls[0], [again] = vi.mocked(portalApi.createRequest).mock.calls[1]
  expect(first).toEqual({ request_id: expect.any(String), request_type: 'training', title: '培训申请：合成审批培训', detail: { training_plan_id: 18, note: '希望学习这门课程' } })
  expect(again).toEqual(first); expect(portalApi.selfEnroll).not.toHaveBeenCalled()
})

it('不需要审批的计划保留员工直接报名', async () => {
  vi.mocked(portalApi.trainingCatalog).mockResolvedValue([item({ approval_required: false })])
  await portal(); fireEvent.click(screen.getByRole('button', { name: '立即报名' }))
  await waitFor(() => expect(portalApi.selfEnroll).toHaveBeenCalledWith(18))
  expect(portalApi.createRequest).not.toHaveBeenCalled()
})

it('已通过的员工可回看成绩和每题对错，不能再次交卷', async () => {
  vi.mocked(portalApi.trainingCatalog).mockResolvedValue([item({ enrolled_by_me: true })])
  vi.mocked(portalApi.getMyExam).mockResolvedValue({ plan_id: 18, plan_title: '合成审批培训', paper_id: 9, paper_title: '合成考试',
    question_count: 1, questions: [], passing_score: 80, extra_attempts: 1, exam_passed: true,
    max_exam_attempts: 2, attempts_left: 1, last_attempt: { attempt_id: 30, score: 100, passed: true,
      passing_score: 80, correct_count: 1, total_questions: 1, submitted_at: '2026-12-03T08:00:00Z',
      question_results: [{ question_id: 7, correct: true }] } })
  await portal()
  fireEvent.click(await screen.findByRole('button', { name: '查看成绩' }))
  const dialog = await screen.findByRole('dialog', { name: '考试：合成审批培训' })
  expect(within(dialog).getByText('第 1 题 · 答对')).toBeInTheDocument()
  expect(within(dialog).queryByRole('button', { name: '参加补考' })).not.toBeInTheDocument()
  expect(within(dialog).queryByRole('button', { name: '交卷' })).not.toBeInTheDocument()
})

it('审批通过正式报名后保留考试入口', async () => {
  vi.mocked(portalApi.trainingCatalog).mockResolvedValue([item({ enrolled_by_me: true })])
  await portal(); fireEvent.click(await screen.findByRole('button', { name: '开始考试' }))
  await screen.findByRole('dialog', { name: '考试：合成审批培训' })
  expect(portalApi.getMyExam).toHaveBeenCalledWith(18); expect(portalApi.selfEnroll).not.toHaveBeenCalled()
})
