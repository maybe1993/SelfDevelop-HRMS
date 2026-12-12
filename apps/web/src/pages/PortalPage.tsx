import { MyApprovalHistory } from '../components/MyApprovalHistory'
import { EmployeeReminders } from '../components/EmployeeReminders'
import { FlowInbox } from '../components/FlowInbox'
import { PayrollAttendanceReview } from '../components/PayrollAttendanceReview'
import { LeaveRequestProof } from '../components/LeaveRequestProof'
import { PersonalLeaveSelector } from '../components/PersonalLeaveSelector'
import { overtimeCompensationText } from '../utils/overtime-compensation'
import { CompLeaveSelector, MyCompLeaveBalance } from '../components/CompLeaveSelector'
import { SalaryAttendanceDates } from '../components/SalaryAttendanceDates'
import { SalaryRateExplanation } from '../components/SalaryRateExplanation'
import { SalaryAdjustmentFields, SalaryAdjustmentResult, salaryAdjustmentDetail } from '../components/SalaryAdjustmentRequest'
import { ContractRequestFields, contractDetail } from '../components/ContractRequestFields'
import { ContractAttachments } from '../components/ContractAttachments'
import { PersonnelAttachments } from '../components/PersonnelAttachments'
import { ContractRequestResult } from '../components/ContractRequestResult'
import { useCurrentPage } from '../utils/use-current-page'
import { SecondmentShiftRequests } from '../components/SecondmentShiftRequests'
import { actualPunctualityText, attendanceDisplay, punctualityAbnormalities } from '../utils/attendance'
import { correctionForm, correctionDetail, type RequestDetail } from '../utils/request-correction'
import { requestTitle, requestTypeLabel } from '../utils/request-labels'
import { PublicOutingSourceModal } from '../components/PublicOutingSourceModal'
import { OvertimeResubmitModal } from '../components/OvertimeResubmitModal'
import { MakeupTimeChoice } from '../components/MakeupTimeChoice'
/**
 * 员工端门户页（/portal）——移动优先的单页自助中心。
 *
 * 设计（对应 frontend-page-design.md 员工端）：
 * - 首页待办卡片 + 快捷申请 + 本月考勤汇总
 * - 六个标签页：首页｜考勤｜申请｜工资｜培训工作台｜更多（合同/社保）
 * - 申请表单极简：类型+标题+说明，提交后状态一目了然
 * - 审批待办出现在首页顶部，员工同时可能是审批人
 */
import { MyAttendanceCalendar } from '../components/MyAttendanceCalendar'
import { MyAttendanceLockNotice } from '../components/MyAttendanceLockNotice'
import MyPieceworkPanel from '../components/MyPieceworkPanel'
import { PieceworkExplanationView } from '../components/PieceworkLines'
import AnnualPayExplanation from '../components/AnnualPayExplanation'
import { AttendanceCapabilityNotice } from '../components/AttendanceCapabilityNotice'
import { useCallback, useEffect, useState, useRef } from 'react'
import {
  Alert, App, Button, Card, DatePicker, Descriptions, Form, Input, InputNumber,
  Modal, Select, Space, Spin, Statistic, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { newRequestId } from '../utils/request-id'
import {
  portalApi,
  type MakeupHints,
  type MyAttendanceSummary,
  type MyContract,
  type MyPayslip,
  type MyRequest,
  type MyTraining,
  type TodoItem,
  type TrainingCatalogItem,
} from '../api/portal'
import {
  payrollApi, type MyPayslipDetail,
} from '../api/payroll'
import { MyInsurancePanel } from '../components/MyInsurancePanel'
import { ErrorState, PageHeader } from '../components/States'
import { MyAttendancePeriodReviews } from '../components/MyAttendancePeriodReviews'
import { TrainingLearningPortalPanel } from '../components/TrainingLearningPanels'
import { RoleAccessProvider, useRoleConfirm } from '../components/RoleAccess'
import { PersonnelRequestResult, type PersonnelRequestSelection } from '../components/PersonnelRequestResult'
import { PersonnelRequestFields } from '../components/PersonnelRequestFields'
import { ResignationDateFields } from '../components/ResignationDateFields'
import { ApprovalTaskActions } from '../components/ApprovalTaskActions'
import { ApprovalContent } from '../components/ApprovalContent'
import { isWriteResultUnconfirmed, type CurrentUser } from '../api/client'

const { Text, Title } = Typography

function useMakeupHints(open: boolean) {
  const [hints, setHints] = useState<MakeupHints>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    setHints(undefined)
    setFailed(false)
    if (!open) return
    let active = true
    portalApi.makeupHints().then(
      (result) => { if (active) setHints(result) },
      () => { if (active) setFailed(true) },
    )
    return () => { active = false }
  }, [open])
  return { hints, failed }
}

function MakeupAttendanceHints({ hints, failed }: ReturnType<typeof useMakeupHints>) {
  if (failed) return <Alert type="warning" message="暂时无法读取考勤提示，仍可填写补卡申请。" />
  if (!hints?.visible) return null
  return (
    <Alert
      style={{ marginBottom: 12 }}
      type="info"
      showIcon
      message="我的考勤异常"
      description={
        <>
          <p>{hints.start} 至 {hints.end}。请按实际打卡情况填写，能否补卡以提交时核对为准。</p>
          {hints.pending && <p>部分日报需要重新计算，暂不显示其异常。</p>}
          {hints.days.length ? (
            <ul style={{ maxHeight: 160, overflowY: 'auto', marginBottom: 0 }}>
              {hints.days.map((day) => (
                <li key={day.work_date}>
                  {day.work_date}{' '}
                  {[
                    day.missing_punch && '缺卡',
                    day.late_minutes > 0 && `迟到 ${day.late_minutes} 分钟`,
                    day.early_leave_minutes > 0 && `早退 ${day.early_leave_minutes} 分钟`,
                  ].filter(Boolean).join('、')}
                </li>
              ))}
            </ul>
          ) : <p>这段时间没有可显示的异常。</p>}
        </>
      }
    />
  )
}

/** W15 反馈③：公式变量编码 → 中文名（员工端静态映射，与管理端 variable-catalog 对齐）。 */
const VAR_LABELS: Record<string, string> = {
  annual_payment: '年度集中发放金额', annual_prior_repayment: '以前待扣款本期扣回', annual_overpayment_repayment: '年度多发款本期扣回', annual_recovery_refund: '年度多收款本期退还', annual_monthly_basis: '年度方案日常计薪月基数',
  base_salary: '薪资档案_基本工资', annual_salary: '薪资档案_年薪',
  position_salary: '薪资档案_岗位工资', meal_allowance: '薪资档案_餐补',
  performance_bonus: '薪资档案_绩效奖金',
  piecework_pay: '计件资料_已审核计件金额',
  standard_days: '考勤_应出勤天数', actual_days: '考勤_实出勤天数',
  standard_minutes: '考勤_应出勤分钟', actual_minutes: '考勤_实出勤分钟',
  workday_ot_minutes: '考勤_工作日加班分钟', restday_ot_minutes: '考勤_休息日加班分钟',
  holiday_ot_minutes: '考勤_法定节假日加班分钟', total_ot_minutes: '考勤_加班分钟合计',
  late_minutes: '考勤_迟到分钟', early_leave_minutes: '考勤_早退分钟',
  leave_minutes: '考勤_请假分钟', leave_days: '考勤_请假天数',
  absent_days: '考勤_旷工天数', absent_minutes: '考勤_已核定旷工分钟',
  missing_punch_days: '考勤_缺卡天数',
  si_employee: '社保公积金_个人合计', hf_employee: '社保公积金_公积金个人',
  si_employer: '社保公积金_单位合计', hf_employer: '社保公积金_公积金单位',
  si_base: '社保公积金_申报基数', hf_base: '社保公积金_公积金基数',
  standard_workdays: '口径_月工作日', daily_work_hours: '口径_每日标准工时',
  monthly_salary_days: '口径_月计薪天数',
  workday_ot_rate: '口径_工作日加班倍率', restday_ot_rate: '口径_休息日加班倍率',
  holiday_ot_rate: '口径_法定节假日加班倍率',
  employed_days: '口径_当月在册天数', calendar_days: '口径_当月自然天数',
  daily_rate: '派生_日薪', hourly_rate: '派生_时薪',
  workday_ot_pay: '派生_工作日加班费', restday_ot_pay: '派生_休息日加班费',
  holiday_ot_pay: '派生_法定节假日加班费', total_ot_pay: '派生_加班费合计',
  attendance_factor: '派生_出勤折算系数',
}

function prettifyFormula(formula: string): string {
  return formula.replace(/[A-Za-z_][A-Za-z0-9_]*/g, (tok) => VAR_LABELS[tok] ?? tok)
}

const FLOW_TAG: Record<string, { color: string; text: string }> = {
  pending: { color: 'blue', text: '审批中' },
  approved: { color: 'green', text: '已通过' },
  rejected: { color: 'red', text: '已驳回' },
  withdrawn: { color: 'default', text: '已撤回' },
  terminated: { color: 'default', text: '已终止' },
}

function fmtMoney(v: string | undefined): string {
  if (!v) return '-'
  const n = Number(v)
  return Number.isFinite(n) ? n.toLocaleString('zh-CN', { minimumFractionDigits: 2 }) : v
}

export default function PortalPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} read="portal:access" permission="portal:access"><PortalContent user={user} /></RoleAccessProvider>
}

function PortalContent({ user }: { user?: CurrentUser | null }) {
  const isCurrentPage = useCurrentPage()
  const [publicSourceRequest, setPublicSourceRequest] = useState<number | null>(null)
  const [salaryRequest, setSalaryRequest] = useState<{ id: number; edit: boolean } | null>(null)
  const [historyId,setHistoryId] = useState<number | null>(null)
  const [leaveRequest, setLeaveRequest] = useState<{ id: number; edit: boolean } | null>(null)
  const [contractRequest, setContractRequest] = useState<{ id: number; edit: boolean } | null>(null)
  const [personnelRequest, setPersonnelRequest] = useState<PersonnelRequestSelection | null>(null)
  const [overtimeResubmit, setOvertimeResubmit] = useState<number | null>(null)
  const [tab, setTab] = useState('home')
  const [reviewPayrollMonth, setReviewPayrollMonth] = useState(false)
  const [period, setPeriod] = useState(dayjs().format('YYYY-MM'))
  const [att, setAtt] = useState<MyAttendanceSummary | null>(null)
  const [todos, setTodos] = useState<TodoItem[]>([])
  const [requests, setRequests] = useState<MyRequest[]>([])
  const [requestPage, setRequestPage] = useState(1)
  const [requestTotal, setRequestTotal] = useState(0)
  const [requestLoading, setRequestLoading] = useState(false)
  const [requestError, setRequestError] = useState(false)
  const [requestReload, setRequestReload] = useState(0)
  const reloadRequests = (firstPage = false) => {
    if (firstPage) setRequestPage(1)
    setRequestReload(value => value + 1)
  }
  useEffect(() => {
    let current = true
    setRequests([]); setRequestTotal(0); setRequestLoading(true); setRequestError(false)
    void portalApi.myRequestsPage(requestPage).then(result => {
      if (!current) return
      const expected = Math.min(50, Math.max(0, result.total - (requestPage - 1) * 50))
      if (!Number.isSafeInteger(result.total) || result.total < 0 || result.page !== requestPage
        || result.page_size !== 50 || !Array.isArray(result.items)
        || result.items.length !== expected
        || result.items.some((item, i) => !Number.isSafeInteger(item.instance_id) || item.instance_id <= 0
          || i > 0 && item.instance_id >= result.items[i - 1].instance_id)) {
        throw new Error('申请记录暂时无法核对，请重试')
      }
      const lastPage = Math.max(1, Math.ceil(result.total / 50))
      if (requestPage > lastPage) { setRequestPage(lastPage); return }
      setRequests(result.items); setRequestTotal(result.total)
    }).catch(() => { if (current) { setRequests([]); setRequestTotal(0); setRequestError(true) } })
      .finally(() => { if (current) setRequestLoading(false) })
    return () => { current = false }
  }, [requestPage, requestReload])
  const [payslips, setPayslips] = useState<MyPayslip[]>([])
  const [contracts, setContracts] = useState<MyContract[]>([])
  const [training, setTraining] = useState<MyTraining[]>([])
  const [catalog, setCatalog] = useState<TrainingCatalogItem[]>([])
  const [enrolling, setEnrolling] = useState<number | null>(null)
  // W13 反馈⑫：员工端考试
  const [exam, setExam] = useState<Awaited<ReturnType<typeof portalApi.getMyExam>> | null>(null)
  const [examOpen, setExamOpen] = useState(false)
  const [examAnswers, setExamAnswers] = useState<Record<string, string | string[]>>({})
  const [examResult, setExamResult] = useState<import('../api/training').TrainingExamResult | null>(null)
  const [examLoading, setExamLoading] = useState(false)
  // W14 反馈⑩：已报名计划的考试状态预取（次数用完/无试卷 → 按钮置灰）
  const [examState, setExamState] = useState<Record<number, 'ok' | 'exhausted' | 'passed' | 'no_paper'>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [applyModal, setApplyModal] = useState(false)
  const [editRequest, setEditRequest] = useState<MyRequest | null>(null)
  const [editSource, setEditSource] = useState<RequestDetail | null>(null)
  const [editError, setEditError] = useState('')
  const submitting = useRef(false)
  const applyRequestId = useRef<string | null>(null)
  const openApply = () => { setEditRequest(null); applyRequestId.current = newRequestId(); applyForm.resetFields(); setApplyModal(true) }
  const openTrainingApply = (plan: TrainingCatalogItem) => {
    if (!plan.approval_required || plan.reservation_status === 'held' || plan.enrolled_by_me || plan.seats_left <= 0) return
    setEditRequest(null); applyRequestId.current = newRequestId(); applyForm.resetFields()
    applyForm.setFieldsValue({ request_type: 'training', training_plan_id: plan.plan_id, title: `培训申请：${plan.title}`.slice(0, 60) })
    setApplyModal(true)
  }
  const [slipDetail, setSlipDetail] = useState<MyPayslipDetail | null>(null)
  const [applyForm] = Form.useForm()
  useEffect(() => {
    if (!applyModal || !editRequest) return
    let current = true
    portalApi.requestDetail(editRequest.instance_id).then(detail => {
      if (!current) return
      applyForm.setFieldsValue(correctionForm(editRequest, detail))
      setEditSource(detail)
    }).catch(e => {
      if (current) setEditError(e instanceof Error ? e.message : '暂时无法读取原申请，请关闭后重试。')
    })
    return () => { current = false }
  }, [applyForm, applyModal, editRequest])
  const applyType = Form.useWatch('request_type', applyForm)
  const catalogKind = Form.useWatch('catalog_kind', {form:applyForm,preserve:true})
  const punchType = Form.useWatch('punch_type', applyForm)
  const makeupHints = useMakeupHints(applyModal && applyType === 'punch_correction')
  const correctingPunch = applyType === 'punch_correction' && (punchType === 'correct_in' || punchType === 'correct_out')
  const bothPunches = applyType === 'punch_correction' && punchType === 'both'
  const legacyTrip = editRequest?.business_type === 'business_trip' && editSource?.form.time_mode !== 'specified'
  const invalidPunch = bothPunches && !makeupHints.hints?.allow_both || correctingPunch && !makeupHints.hints?.allow_correction
  const selectedPlan = Form.useWatch('training_plan_id', applyForm)
  const editedTraining = editRequest?.business_type === 'training'
  const openPlan = catalog.some(plan => plan.plan_id === selectedPlan && plan.approval_required && !plan.enrolled_by_me
    && plan.reservation_status !== 'held' && plan.seats_left > 0)
  const editBlocked = !!editRequest && (!editSource || editSource.instance_id !== editRequest.instance_id
    || invalidPunch || (editedTraining && !openPlan))
  const originalPlan = editedTraining ? editSource?.form.training_plan_id : null
  const trainingOptions = catalog.filter(plan => plan.approval_required).map(plan => ({
    value:plan.plan_id, label:`${plan.title}（剩余${plan.seats_left}个名额）`,
    disabled:plan.reservation_status === 'held' || plan.enrolled_by_me || plan.seats_left <= 0,
  }))
  if (typeof originalPlan === 'number' && !trainingOptions.some(option => option.value === originalPlan)) {
    const name = editSource?.form.training_plan_name
    trainingOptions.push({value:originalPlan, label:typeof name === 'string' ? name + '（当前未开放）' : '原培训计划（当前未开放）', disabled:true})
  }
  const rejection = editSource?.timeline?.filter(entry => entry.action === 'reject' && entry.comment).at(-1)?.comment
  const { message: toast } = App.useApp()
  const confirmations = useRoleConfirm()

  /* W14 反馈⑩：预取考试状态（在 catalog 加载后调用） */
  const prefetchExamStates = useCallback(async (planIds: number[]) => {
    setExamState((prev) => {
      const next = { ...prev }
      for (const pid of planIds) {
        if (next[pid] === undefined) next[pid] = 'ok'
      }
      return next
    })
    await Promise.all(planIds.map(async (pid) => {
      try {
        const d = await portalApi.getMyExam(pid)
        setExamState(prev => ({ ...prev, [pid]: d.exam_passed ? 'passed' : d.attempts_left === 0 ? 'exhausted' : 'ok' }))
      } catch {
        // 404 = 没有配置试卷
        setExamState((prev) => ({ ...prev, [pid]: 'no_paper' }))
      }
    }))
  }, [])

  const loadSequence = useRef(0)
  const load = useCallback(async () => {
    const sequence = ++loadSequence.current
    setLoading(true)
    setError(null)
    try {
      const [a, td, ps, ct, tr, cat] = await Promise.all([
        portalApi.attendanceSummary(period),
        portalApi.todo(),
        payrollApi.myPayslips(),
        portalApi.contracts(),
        portalApi.training(),
        portalApi.trainingCatalog(),
      ])
      if (sequence !== loadSequence.current) return
      setAtt({ ...a, days: a.days.map(attendanceDisplay) })
      setTodos(td)
      setPayslips(ps)
      setContracts(ct)
      setTraining(tr)
      setCatalog(cat as TrainingCatalogItem[])
    } catch (e) {
      if (sequence === loadSequence.current) setError(e)
    } finally {
      if (sequence === loadSequence.current) setLoading(false)
    }
  }, [period])

  useEffect(() => {
    void load()
    return () => { loadSequence.current++ }
  }, [load])

  // W14 反馈⑩：加载已报名计划的考试状态（次数用完/无试卷 → 按钮置灰）
  useEffect(() => {
    const ids = catalog
      .filter((c) => c.enrolled_by_me && c.reservation_status !== 'held')
      .map((c) => c.plan_id)
    if (ids.length > 0) void prefetchExamStates(ids)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalog])

  /* W11：员工自主报名培训 */
  const doSelfEnroll = async (planId: number) => {
    const plan = catalog.find(item => item.plan_id === planId)
    if (!plan || plan.approval_required || plan.reservation_status === 'held' || plan.enrolled_by_me || plan.seats_left <= 0) return
    setEnrolling(planId)
    try {
      const res = await portalApi.selfEnroll(planId)
      if (res.idempotent) toast.info(res.message)
      else toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '报名失败')
    } finally {
      setEnrolling(null)
    }
  }

  /* W13 反馈⑧：按申请类型收集结构化表单字段（随 form_snapshot 供审批人查看与条件分支求值） */
  const buildApplyDetail = (values: Record<string, unknown>): Record<string, unknown> => {
    const t = String(values.request_type)
    const detail: Record<string, unknown> = {}
    if (values.detail) detail.note = String(values.detail)
    if (t === 'salary_adjust') return salaryAdjustmentDetail(values)
    if (t === 'contract') return contractDetail(values)
    if (t === 'leave' || t === 'compensatory') {
      if (values.proof_id) detail.proof_id = String(values.proof_id)
      detail.leave_type = t === 'compensatory' ? String(values.comp_leave_type) : String(values.leave_type)
      detail.start_date = values.leave_start ? String(values.leave_start) : undefined
      detail.end_date = values.leave_end ? String(values.leave_end) : undefined
      // 请假天数由服务器按假别和排班计算，前端不再手工指定。
      if (values.leave_start_time) detail.start_time = String(values.leave_start_time)
      if (values.leave_end_time) detail.end_time = String(values.leave_end_time)
    } else if (t === 'overtime') {
      detail.ot_date = values.ot_date ? String(values.ot_date) : undefined
      detail.start_time = values.ot_start ? String(values.ot_start) : undefined
      detail.end_time = values.ot_end ? String(values.ot_end) : undefined
      detail.hours = values.ot_hours != null ? Number(values.ot_hours) : undefined
      detail.ot_kind = String(values.ot_kind ?? 'workday')
    } else if (t === 'business_trip') {
      detail.destination = values.trip_destination ? String(values.trip_destination) : undefined
      detail.start_date = values.trip_start ? String(values.trip_start) : undefined
      detail.end_date = values.trip_end ? String(values.trip_end) : undefined
      detail.time_mode = 'specified'
      detail.start_time = values.trip_start_time
      detail.end_time = values.trip_end_time
    } else if (t === 'outing') {
      detail.destination = values.outing_destination ? String(values.outing_destination) : undefined
      detail.date = values.outing_date ? String(values.outing_date) : undefined
      detail.start_time = values.outing_start ? String(values.outing_start) : undefined
      detail.end_time = values.outing_end ? String(values.outing_end) : undefined
    } else if (t === 'punch_correction') {
      detail.date = values.punch_date ? String(values.punch_date) : undefined
      detail.work_date = values.punch_work_date ? String(values.punch_work_date) : undefined
      if (correctingPunch) {
        detail.correct_existing = true
        detail.punch_type = values.punch_type === 'correct_out' ? 'punch_out' : 'punch_in'
      } else {
        detail.punch_type = bothPunches ? 'punch_in' : String(values.punch_type ?? 'punch_in')
      }
      if (bothPunches) {
        detail.out_date = String(values.punch_out_date)
        detail.out_time = String(values.punch_out_time)
        if (values.punch_out_time_occurrence) detail.out_time_occurrence = values.punch_out_time_occurrence
      }
      detail.time = values.punch_time ? String(values.punch_time) : undefined
      if (values.punch_time_occurrence) detail.time_occurrence = values.punch_time_occurrence
    } else if (t === 'regular' || t === 'transfer') {
      detail.effective_date = values.personnel_date
      if (t === 'transfer') {
        detail.department_id = values.personnel_department
        if (values.personnel_position != null) detail.position_id = values.personnel_position
      }
    } else if (t === 'resign') {
      detail.last_work_date = values.last_work_date
      detail.last_pay_date = values.last_pay_date
    } else if (t === 'training') {
      detail.training_plan_id = Number(values.training_plan_id)
    }
    return detail
  }

  /* W13 反馈⑫：开始考试 */
  const startExam = async (planId: number) => {
    const plan = catalog.find(item => item.plan_id === planId)
    if (!plan?.enrolled_by_me || plan.reservation_status === 'held') return
    setExamLoading(true)
    try {
      const data = await portalApi.getMyExam(planId)
      setExam(data)
      setExamAnswers({})
      setExamResult(data.last_attempt)
      setExamOpen(true)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '加载考试失败')
    } finally {
      setExamLoading(false)
    }
  }

  const submitExam = async () => {
    if (!exam || exam.exam_passed || exam.attempts_left === 0 || busy) return
    setBusy(true)
    try {
      // W15 反馈④：多选数组归一为排序字母串（后端按字符串比对，如 "AB"）
      const normalized: Record<string, string> = {}
      Object.entries(examAnswers).forEach(([qid, ans]) => {
        normalized[qid] = Array.isArray(ans) ? ans.join('') : ans
      })
      const res = await portalApi.submitMyExam(exam.plan_id, {
        answers: normalized,
      })
      setExamResult(res)
      setExam({ ...exam, exam_passed: res.passed === true, last_attempt: res,
        attempts_used: (exam.attempts_used ?? 0) + 1,
        attempts_left: exam.attempts_left == null ? null : Math.max(0, exam.attempts_left - 1) })
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '交卷失败')
    } finally {
      setBusy(false)
    }
  }

  const submitApply = async (values: Record<string, unknown>) => {
    if (!isCurrentPage() || submitting.current || editBlocked || invalidPunch) return
    submitting.current = true
    setBusy(true)
    try {
      const detail = buildApplyDetail(values)
      if (editRequest && editSource) {
        const res = await portalApi.resubmitRequest(editRequest.instance_id, correctionDetail(editSource, detail))
        if (!isCurrentPage()) return
        toast.success(res.message)
      } else {
        const res = await portalApi.createRequest({
          request_id: applyRequestId.current ?? (applyRequestId.current = newRequestId()),
          request_type: values.request_type === 'compensatory' ? 'leave' : String(values.request_type),
          title: String(values.title), detail,
        })
        if (!isCurrentPage()) return
        if (res.idempotent) toast.info(res.message)
        else toast.success(res.message)
      }
      setApplyModal(false)
      applyForm.resetFields()
      applyRequestId.current = null
      reloadRequests(!editRequest)
      setEditRequest(null)
      setEditSource(null)
      await load()
    } catch (e) {
      const message = e instanceof Error && e.message.trim() && !isWriteResultUnconfirmed(e)
        ? e.message
        : '暂时无法确认本次申请是否提交。请在另一个标签页打开员工中心，到“我的申请”核对。找不到这次申请，再回到当前表单重试。'
      toast.error(message)
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  const openSlip = async (detailId: number) => {
    try {
      const d = await payrollApi.myPayslipDetail(detailId)
      setSlipDetail(d)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '加载失败')
    }
  }

  const ackSlip = async (detailId: number) => {
    try {
      const res = await payrollApi.acknowledge(detailId)
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '确认失败')
    }
  }

  const todoColumns: ColumnsType<TodoItem> = [
    {
      title: '申请', key: 't',
      render: (_, t) => (
        <Space direction="vertical" size={0}>
          <Text strong>
            {requestTitle(t.business_type, t.form?.title)}
            <Text type="secondary" style={{ fontSize: 12 }}> · {String(t.form?.applicant_name ?? '')}</Text>
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {t.node_name} · {t.submitted_at ? dayjs(t.submitted_at).format('MM-DD HH:mm') : ''}
            {(t as unknown as { group_pending?: number }).group_pending != null
              && (t as unknown as { group_pending?: number }).group_pending! > 1
              ? ` · ${((t as unknown as { need_all_or?: string }).need_all_or === 'all' ? '会签' : '多人')}${(t as unknown as { group_pending?: number }).group_pending} 人待审`
              : ''}
          </Text>
          <ApprovalContent item={t}/>
        </Space>
      ),
    },
    {
      title: '操作', width: 130,
      render: (_, t) => t.can_act === true ? (
        <ApprovalTaskActions item={t} saved={() => void load()}/>
      ) : <Text type="secondary">{t.business_type === 'si_change' ? '旧参保申请仅供查阅' : '需核对查看权限'}</Text>,
    },
  ]

  const withdrawReq = (r: MyRequest) => {
    confirmations.confirm({
      title: '撤回该申请？',
      content: '仅限尚无审批人处理过的申请；撤回后可重新发起。',
      okText: '撤回',
      onOk: async () => {
        try {
          const res = await portalApi.withdrawRequest(r.instance_id)
          toast.success(res.message)
          reloadRequests()
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
        }
      },
    })
  }

  const urgeReq = async (r: MyRequest) => {
    try {
      const res = await portalApi.urgeRequest(r.instance_id)
      toast.success(res.message)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '催办失败')
    }
  }

  const resubmitReq = (r: MyRequest) => {
    if (r.business_type === 'leave') { setLeaveRequest({id:r.instance_id, edit:true}); return }
    if (r.business_type === 'salary_adjust') { setSalaryRequest({ id: r.instance_id, edit: true }); return }
    if (r.business_type === 'contract') { setContractRequest({ id: r.instance_id, edit: true }); return }
    if (r.business_type === 'regular' || r.business_type === 'transfer' || r.business_type === 'resign') {
      setPersonnelRequest({ id: r.instance_id, kind: r.business_type, intent: 'resubmit' })
      return
    }
    if (r.business_type === 'overtime') { setOvertimeResubmit(r.instance_id); return }
    applyForm.resetFields()
    setEditError('')
    setEditSource(null)
    setEditRequest(r)
    setApplyModal(true)

  }

  const requestColumns: ColumnsType<MyRequest> = [
    { title: '请假天数', dataIndex: 'leave_days', width: 100, render: (v?: string | null) => v == null ? '-' : `${v} 天` },
    { title: '标题', dataIndex: 'title', render: (title: unknown, row) => requestTitle(row.business_type, title) },
    {
      title: '类型', dataIndex: 'business_type', width: 90,
      render: requestTypeLabel,
    },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string, r) => {
        if (s === 'approved' && r.business_type === 'makeup') {
          if (r.makeup_revoked) return <Tag>补卡已撤销</Tag>
          return r.makeup_applied ? <Tag color="green">已补入打卡</Tag> : <Tag color="orange">已通过，待 HR 核对</Tag>
        }
        const m = FLOW_TAG[s] ?? { color: 'default', text: '状态待核对' }
        return <Tag color={m.color}>{m.text}</Tag>
      },
    },
    {
      title: '提交时间', dataIndex: 'submitted_at', width: 130,
      render: (v: string | null) => (v ? dayjs(v).format('MM-DD HH:mm') : '-'),
    },
    {
      title: '操作', key: 'act', width: 200,
      render: (_, r) => {
        const kind = r.business_type
        return <Space size={0}>
          {(kind === 'regular' || kind === 'transfer') && r.status === 'approved' && <Button size="small" type="link" onClick={() => setPersonnelRequest({ id: r.instance_id, kind, intent: 'view' })}>查看生效情况</Button>}
          <Button size="small" type="link" onClick={() => setHistoryId(r.instance_id)}>办理记录</Button>
          {r.business_type === 'leave' && <Button size="small" type="link" onClick={() => setLeaveRequest({ id:r.instance_id, edit:false })}>查看请假申请</Button>}
          {r.business_type === 'salary_adjust' && <Button size="small" type="link" onClick={() => setSalaryRequest({ id: r.instance_id, edit: false })}>查看调薪申请</Button>}
          {r.business_type === 'contract' && <Button size="small" type="link" onClick={() => setContractRequest({ id: r.instance_id, edit: false })}>查看合同申请</Button>}
          {kind === 'resign' && <Button size="small" type="link" onClick={() => setPersonnelRequest({ id: r.instance_id, kind, intent: 'view' })}>查看离职安排</Button>}
          {['outing', 'business_trip'].includes(r.business_type) && r.status === 'approved' && <Button size="small" type="link" onClick={() => setPublicSourceRequest(r.instance_id)}>批准来源</Button>}
          {r.business_type !== 'si_change' && r.status === 'pending' && (
            <Button size="small" type="link" onClick={() => void urgeReq(r)}>催办</Button>
          )}
          {r.business_type !== 'si_change' && r.status === 'pending' && (
            <Button size="small" type="link" danger onClick={() => withdrawReq(r)}>撤回</Button>
          )}
          {r.status === 'rejected' && r.resubmit_message && <Text type="secondary">{r.resubmit_message}</Text>}
          {r.status === 'rejected' && r.can_resubmit === true && (
            <Button size="small" type="link" onClick={() => resubmitReq(r)}>{r.business_type === 'overtime' ? '修改时段后重提' : '重新提交'}</Button>
          )}
        </Space>
      },
    },
  ]

  const slipColumns: ColumnsType<MyPayslip> = [
    { title: '期间', dataIndex: 'period', width: 90 },
    { title: '应发', dataIndex: 'gross_pay', width: 110,
      render: (v: string) => `¥ ${fmtMoney(v)}` },
    { title: '社保', dataIndex: 'si_employee', width: 100,
      render: (v: string) => `-¥ ${fmtMoney(v)}` },
    { title: '公积金', dataIndex: 'hf_employee', width: 100,
      render: (v: string) => `-¥ ${fmtMoney(v)}` },
    { title: '个税', dataIndex: 'tax', width: 100,
      render: (v: string) => `-¥ ${fmtMoney(v)}` },
    { title: '实发', dataIndex: 'final_net_pay', width: 110,
      render: (v: string) => <Text strong>¥ {fmtMoney(v)}</Text> },
    {
      title: '查看明细', key: 'details', width: 100,
      render: (_, p) => (
        <Button size="small" onClick={() => void openSlip(p.detail_id)}>查看明细</Button>
      ),
    },
    {
      title: '收件状态', key: 'receipt', width: 110,
      render: (_, p) => p.acknowledged
        ? <Tag color="green">已确认收到</Tag>
        : <Button size="small" type="link" onClick={() => void ackSlip(p.detail_id)}>确认收到</Button>,
    },
  ]

  const attColumns: ColumnsType<MyAttendanceSummary['days'][number]> = [
    { title: '日期', dataIndex: 'work_date', width: 100,
      render: (v: string) => dayjs(v).format('MM-DD ddd') },
    { title: '原打卡工时(小时)', key: 'raw', width: 120, render: (_, d) => d.raw_attendance ? (d.raw_attendance.actual_minutes / 60).toFixed(1) : '—' },
    { title: '出勤(小时)', dataIndex: 'actual_minutes', width: 100,
      render: (v: number | null) => (v ? (v / 60).toFixed(1) : '-') },
    { title: '外出（单列分钟）', dataIndex: 'outing_minutes', width: 180, render: (v: number | null | undefined, d) => d.needs_recalculation ? '待重算' : v == null ? '暂无单列统计' : <span>{v}分钟<Text type="secondary">（仅供统计，实际出勤请看当天结果）</Text></span> },
    { title: '出差（单列分钟）', dataIndex: 'trip_minutes', width: 180, render: (v: number | null | undefined, d) => d.needs_recalculation ? '待重算' : v == null ? '暂无单列统计' : <span>{v}分钟<Text type="secondary">（仅供统计，实际出勤请看当天结果）</Text></span> },
    { title: '加班补偿', key: 'ot-compensation', width: 180, render: (_, day) =>
      overtimeCompensationText(day.overtime_compensation, day.ot_minutes, day.needs_recalculation) },
    { title: '加班(小时)', dataIndex: 'ot_minutes', width: 100,
      render: (v: number) => (v ? (v / 60).toFixed(1) : '-') },
    { title: '实际迟到／早退', key: 'punctuality', width: 145, render: (_, d) => actualPunctualityText(d) },
    {
      title: '异常', key: 'exc',
      render: (_, d) => {
        if (d.needs_recalculation) return <Tag color="orange">考勤待更新</Tag>
        const { late, early } = punctualityAbnormalities(d)
        return (
          <Space size={4} wrap>
            {d.attendance_result && <Tag color="blue">{d.attendance_result.processing_kind === 'closing' ? `锁定时核定旷工${d.attendance_result.absent_minutes ?? 0}分钟` : d.attendance_result.processing_kind === 'public' ? '已核对公出出勤' : '已按豁免处理'}</Tag>}
            {d.is_absent && <Tag color="red">旷工</Tag>}
            {d.is_missing_punch && <Tag color="orange">缺卡</Tag>}
            {late && <Tag color="orange">迟到{d.actual_late_minutes === undefined && d.late_minutes ? `${d.late_minutes}分` : ''}</Tag>}
            {early && <Tag color="orange">早退{d.actual_early_leave_minutes === undefined && d.early_leave_minutes ? `${d.early_leave_minutes}分` : ''}</Tag>}
            {!d.is_absent && !d.is_missing_punch && !late && !early && <Text type="secondary">正常</Text>}
          </Space>
        )
      },
    },
  ]

  if (loading) {
    return (
      <div style={{ padding: 24, textAlign: 'center' }}>
        <Spin size="large" style={{ marginTop: 80 }} />
      </div>
    )
  }
  if (error) {
    // 未关联员工（403 + employee_id 为空）是管理员常见的「预期失败」：
    // 给出可操作的修复路径，而不是一个无法行动的错误页。
    const isNoEmployee =
      error instanceof Error &&
      (error.message.includes('未关联员工') || error.message.includes('portal:access'))
    if (isNoEmployee) {
      return (
        <div style={{ padding: 24, maxWidth: 720, margin: '0 auto' }}>
          <PageHeader title="员工中心" />
          <Card>
            <Alert
              type="warning"
              showIcon
              message="当前账号还没有关联员工档案"
              description={error.message}
              style={{ marginBottom: 16 }}
            />
            <Space direction="vertical" size={8}>
              <Text strong>如何修复（二选一）：</Text>
              <Text>1. 管理员在「角色权限 → 用户账号」中编辑本账号，关联到花名册中的员工；</Text>
              <Text>2. 若这是纯管理账号（不参与员工自助），无需处理——员工自助功能请用员工账号登录体验。</Text>
            </Space>
            <div style={{ marginTop: 16 }}>
              <Space>
                <Button
                  type="primary"
                  onClick={() => { window.location.href = '/rbac' }}
                >
                  去关联账号
                </Button>
                <Button onClick={() => { reloadRequests(); void load() }}>重新加载</Button>
              </Space>
            </div>
          </Card>
          {user && !user.employee_id && (user.is_super || user.permissions?.includes('portal:access')) && <FlowInbox />}
        </div>
      )
    }
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="员工中心" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  const s = att?.summary

  return (
    <div style={{ padding: 24, maxWidth: 960, margin: '0 auto' }}>
      <PageHeader
        title="员工中心"
        description="我的考勤、申请、工资条与培训记录。待办需要你处理的会显示在首页。"
        extra={<Button icon={<ReloadOutlined />} onClick={() => { reloadRequests(); void load() }}>刷新</Button>}
      />

      <MyAttendanceLockNotice periods={att?.locked_periods} />
      {!!att?.pending_recalculation_days && <Alert type="warning" showIcon style={{ marginBottom: 16 }}
        message={`本月有${att.pending_recalculation_days}天考勤需要更新，以下统计仍为重算前资料。`}
        description="请联系考勤管理员核对并重新计算。完成后，点击「刷新」查看结果。" />}
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: 'home',
            label: '首页',
            children: (
              <Space direction="vertical" size={16} style={{ width: '100%' }}>
                {todos.length > 0 && (
                  <Card title={`待我审批（${todos.length}）`} size="small">
                    <Table rowKey="node_id" size="small" columns={todoColumns}
                           dataSource={todos} pagination={false} />
                  </Card>
                )}
                <Card
                  title="本月考勤汇总"
                  size="small"
                  extra={
                    <DatePicker
                      picker="month"
                      value={dayjs(period + '-01')}
                      allowClear={false}
                      onChange={(d) => d && setPeriod(d.format('YYYY-MM'))}
                    />
                  }
                >
                  {s && (
                    <>
                      <Space size={32} wrap style={{ marginBottom: 8 }}>
                        <Statistic title="有出勤的天数" value={s.worked_days} />
                        <Statistic title="加班(小时)" value={s.ot_hours} />
                        <Statistic title={s.actual_late_minutes == null ? '原统计迟到（分钟）' : '已记录的实际迟到（分钟）'}
                                   value={s.actual_late_minutes ?? s.late_minutes} />
                        <Statistic title="缺卡(天)" value={s.missing_punch_days}
                                   valueStyle={s.missing_punch_days > 0 ? { color: '#cf1322' } : undefined} />
                      </Space>
                      <Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>当天有考勤出勤时间就计1天，不按工时折算。</Text>
                      {s.missing_punch_days > 0 && (
                        <Alert
                          type="warning"
                          showIcon
                          message={`本月有 ${s.missing_punch_days} 天缺卡`}
                          description={<AttendanceCapabilityNotice capabilityKey="makeup" />}
                        />
                      )}
                    </>
                  )}
                </Card>
                <Card
                  title="快捷申请"
                  size="small"
                  extra={
                    <Button type="primary" icon={<PlusOutlined />} onClick={openApply}>
                      发起申请
                    </Button>
                  }
                >
                  <Text type="secondary">
                    请假 / 加班 / 补卡申请提交后走审批流，状态可在「我的申请」查看。
                  </Text>
                </Card>
              </Space>
            ),
          },
          {
            key: 'attendance',
            label: '我的考勤',
            children: (
              <Card
                title={`${period} 考勤明细`}
                size="small"
                extra={
                  <DatePicker
                    picker="month"
                    value={dayjs(period + '-01')}
                    allowClear={false}
                    onChange={(d) => d && setPeriod(d.format('YYYY-MM'))}
                  />
                }
              >
                {tab === 'attendance' && <MyAttendancePeriodReviews />}
                <Button style={{ marginBottom: 12 }} onClick={() => setReviewPayrollMonth(true)}>按工资月份查看考勤</Button>
                {reviewPayrollMonth && tab === 'attendance' && <PayrollAttendanceReview own initialMonth={period} close={() => setReviewPayrollMonth(false)} />}
                {tab === 'attendance' && att?.period === period && <MyAttendanceCalendar key={period} attendance={att} />}
                {tab === 'attendance' && att?.period === period && <SecondmentShiftRequests period={period}
                  onSaved={() => { void reloadRequests() }} />}
                <Table rowKey="work_date" size="small" columns={attColumns}
                       dataSource={att?.days ?? []} pagination={false} scroll={{ x: 1200 }} />
              </Card>
            ),
          },
          { key: 'employee-reminders', label: '我的提醒', children: tab === 'employee-reminders' ? <EmployeeReminders /> : null },
          { key: 'flow-inbox', label: '通知和抄送', children: tab === 'flow-inbox' ? <FlowInbox /> : null },
          {
            key: 'requests',
            label: '我的申请',
            children: (
              <Card
                title="我的申请"
                size="small"
                extra={
                  <Button type="primary" icon={<PlusOutlined />} onClick={openApply}>
                    发起申请
                  </Button>
                }
              >
                {requestError && <Alert type="error" showIcon message="申请记录暂时无法读取，原记录没有改变。"
                  action={<Button onClick={() => reloadRequests()}>重试</Button>} />}
                <Table rowKey="instance_id" size="small" columns={requestColumns}
                       dataSource={requests} loading={requestLoading}
                       pagination={{ current: requestPage, total: requestTotal, pageSize: 50,
                         showSizeChanger: false, showTotal: total => `共 ${total} 条申请`, onChange: setRequestPage }}
                       locale={{ emptyText: requestError ? '请重试后查看申请' : requestLoading ? '正在读取申请' : '还没有提交过申请' }} />
              </Card>
            ),
          },
          {
            key: 'payslip',
            label: '工资条',
            children: (
              <Card title="我的工资条" size="small">
                <Table rowKey="payslip_id" size="small" columns={slipColumns}
                       dataSource={payslips} pagination={false} scroll={{ x: 820 }}
                       locale={{ emptyText: '还没有收到工资条' }} />
              </Card>
            ),
          },
          {
            key: 'training',
            label: '培训工作台',
            children: (
              <Space direction="vertical" size={16} style={{ width: '100%' }}>
                <TrainingLearningPortalPanel user={user} />
                <Card
                  title="可报名课程"
                  size="small"
                  extra={<Text type="secondary" style={{ fontSize: 12 }}>名额有限，报满即止</Text>}
                >
                  {catalog.length === 0 ? (
                    <Text type="secondary">暂无开放报名的培训。开班后这里会显示课程、时间、地点与剩余名额。</Text>
                  ) : (
                    catalog.map((c) => (
                      <div
                        key={c.plan_id}
                        style={{
                          display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                          padding: '10px 12px', border: '1px solid #f0f0f0', borderRadius: 6,
                          marginBottom: 8, background: '#fafafa',
                        }}
                      >
                        <div>
                          <Text strong style={{ fontSize: 14 }}>{c.title}</Text>
                          <div style={{ fontSize: 12, color: '#8c8c8c', marginTop: 2 }}>
                            {c.training_date} {c.location ? `· ${c.location}` : ''}
                            · {c.duration_hours} 学时
                            {c.lecturer ? ` · 讲师 ${c.lecturer}` : ''}
                            · 剩余名额 {c.seats_left}/{c.capacity}
                            {c.approval_required && ' · 需要审批'}
                          </div>
                        </div>
                        {c.reservation_status === 'held' ? (
                          <Space direction="vertical" size={4}><Tag color="blue">审批中，已预留名额</Tag>
                            <Button size="small" onClick={() => setTab('requests')}>到我的申请查看</Button></Space>
                        ) : c.enrolled_by_me ? (
                          <Space size={4}>
                            <Tag color="cyan">已报名</Tag>
                            <Tooltip
                              title={
                                examState[c.plan_id] === 'exhausted'
                                  ? '考试次数已用完，如需重考请联系 HR'
                                  : examState[c.plan_id] === 'no_paper'
                                    ? '该培训还未配置考试试卷'
                                    : undefined
                              }
                            >
                              <Button
                                size="small"
                                type="primary"
                                ghost
                                loading={examLoading}
                                disabled={examState[c.plan_id] === 'no_paper'}
                                onClick={() => void startExam(c.plan_id)}
                              >
                                {['exhausted', 'passed'].includes(examState[c.plan_id]) ? '查看成绩'
                                  : examState[c.plan_id] === 'no_paper' ? '暂无试卷' : '开始考试'}
                              </Button>
                            </Tooltip>
                          </Space>
                        ) : (
                          <Button
                            type="primary" size="small"
                            loading={enrolling === c.plan_id}
                            disabled={c.seats_left <= 0}
                            onClick={() => c.approval_required ? openTrainingApply(c) : void doSelfEnroll(c.plan_id)}
                          >
                            {c.seats_left > 0 ? (c.approval_required ? '申请参加' : '立即报名') : '已满'}
                          </Button>
                        )}
                      </div>
                    ))
                  )}
                </Card>
                <Card title="我的培训记录" size="small">
                  <Table
                    rowKey="enrollment_id"
                    size="small"
                    pagination={false}
                    dataSource={training}
                    locale={{ emptyText: '还没有培训记录——报名的培训完成后会显示在这里' }}
                    columns={[
                      { title: '课程', dataIndex: 'course_name' },
                      { title: '计划', dataIndex: 'plan_title' },
                      { title: '日期', dataIndex: 'training_date', width: 110 },
                      { title: '地点', dataIndex: 'location', width: 110,
                        render: (v: string | null) => v ?? '-' },
                      {
                        title: '状态', dataIndex: 'status', width: 90,
                        render: (st: string) =>
                          st === 'completed' ? <Tag color="green">已完成</Tag>
                            : st === 'absent' ? <Tag color="red">缺勤</Tag>
                              : st === 'attended' ? <Tag color="cyan">已出勤</Tag>
                                : <Tag>已报名</Tag>,
                      },
                      { title: '成绩', dataIndex: 'score', width: 70,
                        render: (v: number | null) => (v == null ? '-' : v) },
                    ]}
                  />
                </Card>
              </Space>
            ),
          },
          {
            key: 'more',
            label: '更多',
            children: (
              <Space direction="vertical" size={16} style={{ width: '100%' }}>
                <MyPieceworkPanel />
                {tab === 'more' && <PersonnelAttachments />}
                <Card title="我的合同" size="small">
                  {contracts.length === 0 ? (
                    <Text type="secondary">暂无合同记录</Text>
                  ) : (
                    contracts.map((c) => (
                      <Descriptions key={c.contract_no} size="small" column={3}
                                    style={{ marginBottom: 8 }} bordered>
                        <Descriptions.Item label="合同号">{c.contract_no}</Descriptions.Item>
                        <Descriptions.Item label="起止">
                          {c.start_date} ~ {c.end_date ?? (c.contract_type === 'open_ended' ? '无固定期限' : '到期日待核对')}
                        </Descriptions.Item>
                        {c.id && <Descriptions.Item label="合同附件"><ContractAttachments contractId={c.id} contractNo={c.contract_no} self /></Descriptions.Item>}
                        <Descriptions.Item label="合同状态">
                          {c.terminated ? '已解除' : c.days_left == null ? (c.contract_type === 'open_ended' ? '无固定期限' : '到期日待核对') : c.days_left < 0 ? '已到期' : c.days_left <= 30
                            ? <Text type="danger">{c.days_left === 0 ? '今天到期' : `还剩 ${c.days_left} 天`}</Text>
                            : `还剩 ${c.days_left} 天`}
                        </Descriptions.Item>
                      </Descriptions>
                    ))
                  )}
                </Card>
                {tab === 'more' && <MyCompLeaveBalance />}
                {tab === 'more' && <MyInsurancePanel key={period} period={period} openPayslips={() => setTab('payslip')} />}
                <Card title="我的培训" size="small" extra={
                  catalog.length > 0 ? <Text type="secondary" style={{ fontSize: 12 }}>以下为可报名课程</Text> : undefined
                }>
                  {catalog.length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                      {catalog.map((c) => (
                        <div
                          key={c.plan_id}
                          style={{
                            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                            padding: '8px 10px', border: '1px solid #f0f0f0', borderRadius: 6,
                            marginBottom: 6,
                          }}
                        >
                          <div>
                            <Text strong>{c.title}</Text>
                            <div style={{ fontSize: 12, color: '#8c8c8c' }}>
                              {c.training_date} {c.location ? `· ${c.location}` : ''}
                              · {c.duration_hours} 学时 · 剩余名额 {c.seats_left}/{c.capacity}
                              {c.approval_required && ' · 需要审批'}
                            </div>
                          </div>
                          {c.reservation_status === 'held' ? (
                            <Space direction="vertical" size={4}><Tag color="blue">审批中，已预留名额</Tag>
                              <Button size="small" onClick={() => setTab('requests')}>到我的申请查看</Button></Space>
                          ) : c.enrolled_by_me ? (
                            <Tag color="cyan">已报名</Tag>
                          ) : (
                            <Button
                              type="primary" size="small"
                              loading={enrolling === c.plan_id}
                              disabled={c.seats_left <= 0}
                              onClick={() => c.approval_required ? openTrainingApply(c) : void doSelfEnroll(c.plan_id)}
                            >
                              {c.seats_left > 0 ? (c.approval_required ? '申请参加' : '报名') : '已满'}
                            </Button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                  <Table
                    rowKey="enrollment_id"
                    size="small"
                    pagination={false}
                    dataSource={training}
                    locale={{ emptyText: '还没有培训记录' }}
                    columns={[
                      { title: '课程', dataIndex: 'course_name' },
                      { title: '日期', dataIndex: 'training_date', width: 110 },
                      {
                        title: '状态', dataIndex: 'status', width: 90,
                        render: (st: string) =>
                          st === 'completed' ? <Tag color="green">已完成</Tag>
                            : st === 'absent' ? <Tag color="red">缺勤</Tag>
                              : st === 'attended' ? <Tag color="cyan">已出勤</Tag>
                                : <Tag>已报名</Tag>,
                      },
                      { title: '成绩', dataIndex: 'score', width: 70,
                        render: (v: number | null) => (v == null ? '-' : v) },
                    ]}
                  />
                </Card>
              </Space>
            ),
          },
        ]}
      />

      {historyId !== null && <MyApprovalHistory key={historyId} id={historyId} close={() => setHistoryId(null)}/>}
      {leaveRequest && <LeaveRequestProof key={leaveRequest.id} id={leaveRequest.id} edit={leaveRequest.edit}
        close={() => setLeaveRequest(null)} saved={() => { reloadRequests(); void load() }} />}
      {publicSourceRequest != null && <PublicOutingSourceModal requestId={publicSourceRequest} onClose={() => setPublicSourceRequest(null)} />}
      {salaryRequest && <SalaryAdjustmentResult key={salaryRequest.id} id={salaryRequest.id} edit={salaryRequest.edit}
        close={() => setSalaryRequest(null)} saved={() => { reloadRequests(); void load() }} />}
      {contractRequest && <ContractRequestResult key={contractRequest.id} id={contractRequest.id} edit={contractRequest.edit}
        close={() => setContractRequest(null)} saved={() => { reloadRequests(); void load() }} />}
      {personnelRequest !== null && <PersonnelRequestResult key={`${personnelRequest.id}-${personnelRequest.kind}-${personnelRequest.intent}`} {...personnelRequest} onClose={() => setPersonnelRequest(null)} onSaved={() => { reloadRequests(); void load() }} />}
      <OvertimeResubmitModal requestId={overtimeResubmit} onClose={() => setOvertimeResubmit(null)} onSubmitted={async () => { reloadRequests(); await load() }} />

      {/* 申请 Modal */}
      <Modal
        title={editRequest ? "修改申请后重新提交" : "发起申请"}
        open={applyModal}
        onCancel={() => { if (!submitting.current) { setApplyModal(false); setEditRequest(null); setEditSource(null) } }}
        okButtonProps={{disabled:editBlocked || invalidPunch}}
        closable={!busy} maskClosable={!busy} keyboard={!busy}
        onOk={() => applyForm.submit()}
        confirmLoading={busy}
        okText={editRequest ? "确认修改并重提" : "提交"}
      >
        {editRequest && !editSource && (editError ? <Alert type="error" message={editError}/> : <Spin aria-label="正在读取原申请"/>)}
        {editRequest && rejection && <Alert type="warning" message="驳回原因" description={rejection}/>}
        {editRequest && makeupHints.hints && invalidPunch && <Alert type="warning" message="当前规则未开放原补卡方式。请核对并重新选择，或联系考勤管理员。"/>}
        {editedTraining && editSource && !openPlan && <Alert type="warning" message="原培训目前不能报名，请重新选择可报名的计划。"
          description={typeof editSource.form.training_plan_name === 'string' ? '原培训：' + editSource.form.training_plan_name : undefined}/>}
        <Form disabled={busy || (!!editRequest && !editSource)} form={applyForm} layout="vertical" onFinish={submitApply}>
          <Form.Item name="request_type" label="类型" rules={[{ required: true, message: '请选择类型' }]}>
            <Select virtual={false} disabled={!!editRequest}
              options={[
                { value: 'leave', label: '请假' },
                { value: 'overtime', label: '加班' },
                { value: 'business_trip', label: '出差' },
                { value: 'outing', label: '外出' },
                { value: 'compensatory', label: '调休（按请假审批）' },
                { value: 'punch_correction', label: '补卡' },
                { value: 'regular', label: '转正' },
                { value: 'transfer', label: '调动' },
                { value: 'resign', label: '离职' },
                { value: 'contract', label: '合同' },
                { value: 'salary_adjust', label: '调薪' },
                { value: 'training', label: '培训' },
              ]}
              placeholder="选择申请类型"
            />
          </Form.Item>
          <Form.Item
            name="title"
            label="标题"
            rules={editRequest ? [] : [
              { required: true, message: '请填写标题' },
              { max: 60, message: '标题不超过 60 字' },
            ]}
          >
            <Input readOnly={!!editRequest} placeholder="如：10月20日事假" />
          </Form.Item>
          {applyModal && applyType === 'punch_correction' && <MakeupAttendanceHints {...makeupHints} />}
          {/* W13 反馈⑧：不同申请类型有不同的表单内容 */}
          <Form.Item noStyle shouldUpdate={(p, c) => p.request_type !== c.request_type}>
            {({ getFieldValue }) => {
              const t = getFieldValue('request_type')
              if (t === 'regular' || t === 'transfer') return <PersonnelRequestFields transfer={t === 'transfer'} />
              if (t === 'salary_adjust') return <SalaryAdjustmentFields />
              if (t === 'contract') return <ContractRequestFields />
              if (t === 'resign') return <ResignationDateFields />
              if (t === 'training') return <>
                <Alert type="info" showIcon style={{ marginBottom: 12 }} message="提交后先预留名额，审批通过后正式报名。驳回或撤回会释放名额；审批期间不能直接报名或考试。" />
                <Form.Item name="training_plan_id" label="培训计划" rules={[{ required: true, message: '请选择需要审批的培训计划' }]}>
                  <Select placeholder="选择需要审批的培训计划" options={trainingOptions} />
                </Form.Item>
              </>
              if (t === 'leave' || t === 'compensatory') {
                const shortcut = t === 'compensatory'
                const comp = shortcut || catalogKind === 'compensatory'
                return (
                  <>
                    {shortcut ? <CompLeaveSelector /> : <PersonalLeaveSelector />}
                    <Space size={12}>
                      <Form.Item name="leave_start" label="开始日期" rules={[{ required: true, message: '请填写开始日期' }]}>
                        <Input type="date" />
                      </Form.Item>
                      <Form.Item name="leave_end" label="结束日期" rules={[{ required: true, message: '请填写结束日期' }]}>
                        <Input type="date" />
                      </Form.Item>
                      <Form.Item name="leave_start_time" label={comp ? '开始时间' : '开始时间（选填）'} rules={comp ? [{ required: true, message: '请填写调休开始时间' }] : []}><Input type="time" /></Form.Item>
                      <Form.Item name="leave_end_time" label={comp ? '结束时间' : '结束时间（选填）'} rules={comp ? [{ required: true, message: '请填写调休结束时间' }] : []}><Input type="time" /></Form.Item>
                      <Alert type="info" showIcon message="请假天数由系统按假别和排班计算。按工作日计算时，请先补齐起止日期及前一天的工作班或休息班；审批中也会预占额度。" />
                    </Space>
                  </>
                )
              }
              if (t === 'overtime') {
                return (
                  <>
                      <Alert type="info" showIcon message="请按实际起止时刻填写加班时数，最多保留两位小数。批准后还需核对考勤。同一段加班按考勤管理员设定的规则付加班费或转调休。" style={{ marginBottom: 12 }} />
                    <Space size={12}>
                      <Form.Item name="ot_date" label="加班日期" rules={[{ required: true, message: '请填写加班日期' }]}>
                        <Input type="date" />
                      </Form.Item>
                      <Form.Item name="ot_start" label="开始时间" rules={[{ required: true, message: '请填写开始时间' }]}>
                        <Input type="time" />
                      </Form.Item>
                      <Form.Item name="ot_end" label="结束时间" rules={[{ required: true, message: '请填写结束时间' }]}>
                        <Input type="time" />
                      </Form.Item>
                    </Space>
                    <Space size={12}>
                      <Form.Item name="ot_hours" label="加班时数" rules={[{ required: true, message: '请填写加班时数' }]}>
                        <InputNumber min={0.5} max={24} step={0.5} addonAfter="小时" />
                      </Form.Item>
                      <Form.Item name="ot_kind" label="加班类型" initialValue="workday">
                        <Select style={{ width: 150 }} options={[
                          { value: 'workday', label: '工作日延时' },
                          { value: 'restday', label: '休息日加班' },
                          { value: 'holiday', label: '法定节假日加班' },
                        ]} />
                      </Form.Item>
                    </Space>
                  </>
                )
              }
              if (t === 'business_trip') {
                return (
                  <Space size={12} wrap>
                    <Form.Item name="trip_destination" label="目的地" rules={[{ required: true, message: '请填写目的地' }]}>
                      <Input placeholder="如：上海出差" />
                    </Form.Item>
                    <Form.Item name="trip_start" label="申报开始日期" rules={[{ required: true, message: '请填写开始日期' }]}>
                      <Input type="date" />
                    </Form.Item>
                    <Form.Item name="trip_end" label="申报结束日期" rules={[{ required: true, message: '请填写结束日期' }]}>
                      <Input type="date" />
                    </Form.Item>
                    {legacyTrip ? <span>原出差申请只登记了日期。如需填写具体时刻，请另发一份出差申请。</span> : <>
                    <Form.Item name="trip_start_time" label="申报开始时间" rules={[{ required: true, message: '请填写申报开始时间' }]}><Input type="time" /></Form.Item>
                    <Form.Item name="trip_end_time" label="申报结束时间" rules={[{ required: true, message: '请填写申报结束时间' }]}><Input type="time" /></Form.Item>
                      <span>按上海时间填写，跨午夜请明确填次日。批准后保留申报时刻；计入出勤须由HR启用公出方案并重算考勤，休息日不自动增加出勤或加班。</span></>}
                  </Space>
                )
              }
              if (t === 'outing') {
                return (
                  <Space size={12} wrap>
                    <Form.Item name="outing_destination" label="目的地" rules={[{ required: true, message: '请填写目的地' }]}>
                      <Input placeholder="如：客户现场" />
                    </Form.Item>
                    <Form.Item name="outing_date" label="日期" rules={[{ required: true, message: '请填写日期' }]}>
                      <Input type="date" />
                    </Form.Item>
                    <Form.Item name="outing_start" label="开始时间" rules={[{ required: true, message: '请填写开始时间' }]}>
                      <Input type="time" />
                    </Form.Item>
                    <Form.Item name="outing_end" label="结束时间" rules={[{ required: true, message: '请填写结束时间' }]}>
                      <Input type={editRequest && editSource?.form.end_time === '24:00' ? 'text' : 'time'} />
                    </Form.Item>
                  </Space>
                )
              }
              return null
            }}
          </Form.Item>
          {applyType === 'punch_correction' && (
            <>
              <Space size={12} wrap>
                <Form.Item name="punch_work_date" label="排班日期" rules={[{ required: true, message: '请填写要补的班次日期' }]}>
                  <Input type="date" />
                </Form.Item>
                <Form.Item name="punch_type" label="补卡类型" initialValue="punch_in">
                  <Select style={{ minWidth: 150 }} options={[
                    { value: 'punch_in', label: '上班卡' },
                    { value: 'punch_out', label: '下班卡' },
                    ...(makeupHints.hints?.allow_both || (editRequest && bothPunches) ? [{ value: 'both', label: '同时补两张卡', disabled: !makeupHints.hints?.allow_both }] : []),
                    ...(makeupHints.hints?.allow_correction || (editRequest && correctingPunch) ? [
                      { value: 'correct_in', label: '更正已有上班卡', disabled: !makeupHints.hints?.allow_correction },
                      { value: 'correct_out', label: '更正已有下班卡', disabled: !makeupHints.hints?.allow_correction },
                    ] : []),
                  ]} />
                </Form.Item>
              </Space>
              <Space size={12} wrap>
                <Form.Item name="punch_date" label={bothPunches ? '实际上班日期' : '实际打卡日期'} rules={[{ required: true, message: '请填写实际打卡日期' }]}>
                  <Input type="date" />
                </Form.Item>
                <Form.Item name="punch_time" label={bothPunches ? '实际上班时间' : '补卡时间'} rules={[{ required: true, message: '请填写实际打卡时间' }]}>
                  <Input type="time" />
                </Form.Item>
                {applyModal && <MakeupTimeChoice />}
                {bothPunches && (
                  <>
                    <Form.Item name="punch_out_date" label="实际下班日期" preserve={false} rules={[{ required: true, message: '请填写实际下班日期' }]}>
                      <Input type="date" />
                    </Form.Item>
                    <Form.Item name="punch_out_time" label="实际下班时间" preserve={false} rules={[{ required: true, message: '请填写实际下班时间' }]}>
                      <Input type="time" />
                    </Form.Item>
                    {applyModal && <MakeupTimeChoice out />}
                  </>
                )}
              </Space>
              {bothPunches && <Alert type="info" message="两张卡一起审批，批准后计两次。" />}
            </>
          )}
          <Form.Item name="detail" label={correctingPunch ? '更正原因' : '说明（可选）'}
            rules={correctingPunch ? [{ required: true, whitespace: true, message: '请填写更正原因' }] : []}>
            <Input.TextArea rows={3} placeholder="补充说明将随申请单提交给审批人" />
          </Form.Item>
        </Form>
      </Modal>

      {/* W13 反馈⑫：员工考试弹窗 */}
      <Modal
        title={exam ? `考试：${exam.plan_title}` : '考试'}
        open={examOpen}
        onCancel={() => setExamOpen(false)}
        footer={
          examResult ? (
            <Space>
              {!exam?.exam_passed && exam?.attempts_left !== 0 && <Button onClick={() => { setExamResult(null); setExamAnswers({}) }}>参加补考</Button>}
              <Button type="primary" onClick={() => setExamOpen(false)}>完成</Button>
            </Space>
          ) : (
            <Space>
              <Button onClick={() => setExamOpen(false)}>取消</Button>
              <Button
                type="primary"
                loading={busy}
                disabled={!exam || exam.exam_passed || exam.attempts_left === 0 || Object.keys(examAnswers).length === 0}
                onClick={() => void submitExam()}
              >
                交卷
              </Button>
            </Space>
          )
        }
        width={640}
        destroyOnClose
      >
        {exam && (
          <>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 12 }}>
              试卷「{exam.paper_title}」· 共 {exam.question_count} 题 · 及格线 {exam.passing_score} 分
              {exam.max_exam_attempts != null && exam.max_exam_attempts > 0 && (
                <> · 共可考 {exam.max_exam_attempts + (exam.extra_attempts ?? 0)} 次
                  {exam.attempts_left != null && (
                    <Text type={exam.attempts_left > 0 ? undefined : 'danger'}>
                      （已用 {exam.attempts_used ?? 0} 次，剩 {exam.attempts_left} 次）
                    </Text>
                  )}
                </>
              )}
            </Text>
            {examResult ? (
              <div style={{ textAlign: 'center', padding: '24px 0' }}>
                <Statistic
                  title="考试成绩"
                  value={examResult.score}
                  suffix="分"
                  valueStyle={{
                    color: examResult.passed == null ? undefined : examResult.passed ? '#389e0d' : '#cf1322',
                    fontSize: 40,
                  }}
                />
                <Text type="secondary">
                  {examResult.passed == null ? '历史成绩，当时未记录及格线。' : `及格线 ${examResult.passing_score} 分，${examResult.passed ? '已通过。' : '未通过。'}`}
                </Text>
                {examResult.question_results?.map((result, index) =>
                  <div key={result.question_id}>第 {index + 1} 题 · {result.correct ? '答对' : '答错'}</div>)}
              </div>
            ) : (
              exam.questions.map((q, qi) => {
                // W14 反馈⑨：判断题选项固定 正确/错误，提交 true/false；
                // 选择题按选项序号提交字母
                const isTF = q.question_type === 'true_false'
                const opts: { label: string; text: string }[] = isTF
                  ? [{ label: 'true', text: '✓ 正确' }, { label: 'false', text: '✗ 错误' }]
                  : (q.options ?? []).map((opt, j) => ({
                    label: String.fromCharCode(65 + j),
                    text: opt,
                  }))
                return (
                  <div key={q.id} style={{ marginBottom: 16 }}>
                    <Text strong>{qi + 1}. {q.stem}</Text>
                    <Text type="secondary" style={{ fontSize: 11, marginLeft: 6 }}>
                      [{isTF ? '判断题' : q.question_type === 'multi' ? '多选题' : '单选题'}]
                    </Text>
                    <div style={{ marginTop: 6 }}>
                      {opts.map((o) => {
                        const cur = examAnswers[String(q.id)]
                        // W15 反馈④：多选题可多选（数组存储），单选/判断单值互斥
                        const isMulti = q.question_type === 'multi'
                        const selected = isMulti
                          ? Array.isArray(cur) && cur.includes(o.label)
                          : cur === o.label
                        return (
                          <Button
                            key={o.label}
                            size="small"
                            type={selected ? 'primary' : 'default'}
                            style={{ marginRight: 8, marginBottom: 6 }}
                            onClick={() => {
                              setExamAnswers((prev) => {
                                if (!isMulti) return { ...prev, [String(q.id)]: o.label }
                                const arr = Array.isArray(prev[String(q.id)])
                                  ? [...(prev[String(q.id)] as string[])]
                                  : []
                                const idx = arr.indexOf(o.label)
                                if (idx >= 0) arr.splice(idx, 1)
                                else arr.push(o.label)
                                return { ...prev, [String(q.id)]: arr.sort() }
                              })
                            }}
                          >
                            {isTF ? o.text : `${o.label}. ${o.text}`}
                          </Button>
                        )
                      })}
                    </div>
                  </div>
                )
              })
            )}
          </>
        )}
      </Modal>

      {/* 工资条明细 */}
      <Modal
        title={slipDetail ? `${slipDetail.period} 工资条明细` : ''}
        open={slipDetail !== null}
        onCancel={() => setSlipDetail(null)}
        footer={<Button onClick={() => setSlipDetail(null)}>关闭</Button>}
      >
        {slipDetail && (
          <>
            <Descriptions size="small" column={2} bordered style={{ marginBottom: 12 }}>
              <Descriptions.Item label="应发">¥ {fmtMoney(slipDetail.gross_pay)}</Descriptions.Item>
              <Descriptions.Item label="实发">
                <Text strong>¥ {fmtMoney(slipDetail.final_net_pay)}</Text>
              </Descriptions.Item>
              <Descriptions.Item label="社保个人">-¥ {fmtMoney(slipDetail.si_employee)}</Descriptions.Item>
              <Descriptions.Item label="公积金个人">-¥ {fmtMoney(slipDetail.hf_employee)}</Descriptions.Item>
              <Descriptions.Item label="个税">-¥ {fmtMoney(slipDetail.tax)}</Descriptions.Item>
            </Descriptions>
            {!!slipDetail.adjustments?.length && <section aria-label="本期工资调整">
              <Typography.Title level={5}>本期工资调整</Typography.Title>
              <p>调整前实发 {fmtMoney(slipDetail.net_pay)} 元，调整后实发 {fmtMoney(slipDetail.final_net_pay)} 元。</p>
              <ul>{slipDetail.adjustments.map((adjustment, index) =>
                <li key={index}>{adjustment.type === 'supplement' ? '补发' : adjustment.type === 'reversal' ? '扣回' : '调整'}
                  {' '}{fmtMoney(adjustment.amount)} 元{adjustment.reason && '（' + adjustment.reason + '）'}</li>
              )}</ul>
            </section>}
            <SalaryAttendanceDates value={slipDetail.attendance_period} />
            {slipDetail.attendance_explanation && <Alert type="info" showIcon style={{ marginBottom: 12 }}
              message={slipDetail.attendance_explanation.processing_kind === 'closing' ? '本次工资已采用锁定时核定的考勤' : slipDetail.attendance_explanation.processing_kind === 'public' ? '本次工资已采用核对后的公出出勤' : '本次工资已采用考勤豁免结果'}
              description={`方案覆盖${slipDetail.attendance_explanation.days}天，这些日期计入出勤${slipDetail.attendance_explanation.actual_minutes}分钟；${slipDetail.attendance_explanation.processing_kind === 'closing' ? `已核定旷工${slipDetail.attendance_explanation.absent_minutes ?? 0}分钟，已计入出勤的时间不会重复扣减；${slipDetail.attendance_explanation.absence_payroll_effect != null ? `工资方案已因此减少税前可发工资${slipDetail.attendance_explanation.absence_payroll_effect}元，未另加自动扣款；` : ''}` : ''}${slipDetail.attendance_explanation.processing_kind === 'public' ? `公出有效覆盖${slipDetail.attendance_explanation.public_minutes ?? 0}分钟，与打卡重复的时间只算一次；` : ''}其中豁免请假${slipDetail.attendance_explanation.exempt_leave_minutes}分钟，仍按正常规则处理的请假${slipDetail.attendance_explanation.deducted_leave_minutes}分钟。请假申请和假期额度照常保留，不会因此增加加班。`} />}
            <PieceworkExplanationView value={slipDetail.piecework_explanation} />
            <SalaryRateExplanation value={slipDetail.salary_rate_explanation} />
            <AnnualPayExplanation value={slipDetail.annual_explanation} />
            {slipDetail.tax_explanation && <>
              <Title level={5}>本月个税怎么算</Title>
              <Descriptions bordered size="small" column={1}>
                <Descriptions.Item label="本年累计应纳税所得额">¥ {fmtMoney(slipDetail.tax_explanation.cumulative_taxable)}</Descriptions.Item>
                <Descriptions.Item label="本年累计应扣税额">¥ {fmtMoney(slipDetail.tax_explanation.cumulative_tax_due)}</Descriptions.Item>
                <Descriptions.Item label="本月之前累计已扣个税">¥ {fmtMoney(slipDetail.tax_explanation.cumulative_tax_paid_before)}</Descriptions.Item>
                <Descriptions.Item label="本月应扣个税">¥ {fmtMoney(slipDetail.tax_explanation.month_tax)}</Descriptions.Item>
              </Descriptions>
              <Text type="secondary">按本年累计应扣税额减去此前已扣个税计算本月税额；差额小于0时本月扣0，留待后续依法处理。</Text>
            </>}
            <Title level={5}>分项（含计算公式——工资可解释）</Title>
            <Table
              rowKey="code"
              size="small"
              pagination={false}
              dataSource={slipDetail.items}
              columns={[
                { title: '项目', dataIndex: 'name', width: 100 },
                { title: '金额', dataIndex: 'amount', width: 100,
                  render: (v: string, r) => (
                    <span style={{ color: r.item_type === 'deduction' && !v.startsWith('-') ? '#cf1322' : undefined }}>
                      {r.item_type === 'deduction' ? v.startsWith('-') ? '+' : '-' : ''}¥ {fmtMoney(r.item_type === 'deduction' && v.startsWith('-') ? v.slice(1) : v)}
                    </span>
                  ) },
                { title: '公式', dataIndex: 'formula',
                  render: (f: string | null) => f
                    ? <Text code style={{ fontSize: 12 }}>{prettifyFormula(f)}</Text>
                    : '-' },
              ]}
            />
          </>
        )}
      </Modal>
    </div>
  )
}
