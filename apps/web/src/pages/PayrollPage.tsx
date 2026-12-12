import SecondmentPayrollPanel from '../components/SecondmentPayrollPanel'
import { useCurrentPage } from '../utils/use-current-page'
import { BankExportButton } from '../components/PayrollBank'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { ApiError, isWriteResultUnconfirmed, type CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess } from '../components/RoleAccess'
import PayrollTaxPanel from '../components/PayrollTaxPanel'
import { DeclarationExportButton } from '../components/DeclarationExport'
import TaskSalaryReview from '../components/TaskSalaryReview'
import { ScopedPayrollReopen } from '../components/ScopedPayrollReopen'
import { PAYROLL_REOPEN } from '../api/payroll-reopen'
/**
 * 薪资管理页（HR 端）：方案配置 → 校验 → 发布 → 试算 → 锁定。
 *
 * 易用性设计：
 * - 顶部步骤指示当前进行到哪一步，HR 不用猜"下一步该干嘛"
 * - 试算按钮明确说明幂等（可反复点），降低操作顾虑
 * - 锁定前说明个税、按人重开和调整单的处理方式
 * - 公式校验错误逐条列出"哪一项、什么问题"，而不是一个笼统红条
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import dayjs from 'dayjs'
import {
  Alert, App, Button, Card, Checkbox, DatePicker, Descriptions, Form, Input, InputNumber,
  Popover, Select, Space, Steps, Table, Tag, Tooltip, Typography,
} from 'antd'
import {
  CheckCircleOutlined, DeleteOutlined, EditOutlined,
  PlusOutlined, ReloadOutlined, SearchOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  payrollApi,
  type PayrollTask,
  type SalaryDayCountMode,
  type SalaryItem,
  type SalaryScheme,
  type SchemeWorkCalendar,
  type ValidateProblem,
  type VariableGroup,
} from '../api/payroll'
import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

const { Text } = Typography

const DEFAULT_SCHEME_VERSION = 'v1'
const DEFAULT_DAILY_WORK_HOURS = '8'
const DEFAULT_DAY_COUNT_MODE: SalaryDayCountMode = 'fixed_21_75'
const DAY_COUNT_LABELS: Record<SalaryDayCountMode, string> = {
  fixed_21_75: '固定 21.75 天',
  calendar_days: '自然天数',
  workdays: '工作日天数',
  scheduled_days: '排班天数',
}

type SchemeFormValues = Record<string, unknown> & {
  version: string
  day_count_mode: SalaryDayCountMode
  daily_work_hours: string
  work_calendar_id?: number
}

const STATUS_TAG: Record<string, { color: string; label: string }> = {
  draft: { color: 'default', label: '草稿' },
  published: { color: 'green', label: '已发布' },
  calculated: { color: 'blue', label: '试算完成' },
  locked: { color: 'purple', label: '已锁定' },
  void: { color: 'red', label: '已作废' },
}

function StatusTag({ status }: { status: string }) {
  const t = STATUS_TAG[status] ?? { color: 'default', label: '状态待核对' }
  return <Tag color={t.color}>{t.label}</Tag>
}

function formulaUsesVariables(formula: string | null | undefined) {
  return /\b[A-Za-z_][A-Za-z0-9_]*\b/.test(formula ?? '')
}

/** 当前应处的流程步骤（用于顶部 Steps 高亮）。 */
function currentStep(scheme: SalaryScheme | null, tasks: PayrollTask[]): number {
  if (!scheme) return 0
  if (scheme.status !== 'published') {
    return 0
  }
  const locked = tasks.some((t) => t.status === 'locked')
  if (locked) return 3
  const calculated = tasks.some((t) => t.status === 'calculated')
  return calculated ? 2 : 1
}

export default function PayrollPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="payroll:write" read="payroll:read"
    writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['payroll:write', 'payroll:calculate', 'payroll:lock', 'payroll:adjust', 'payroll:issue_payslip'] }}><PayrollContent /></RoleAccessProvider>
}

function PayrollContent() {
  const isCurrentPage = useCurrentPage()
  const access = useRoleAccess()
  const amountsVisible = access.canView('payroll:view_amount', 'payroll')
  const canReopen = amountsVisible && access.can('payroll:read') && access.can(PAYROLL_REOPEN)
  const canCalculate = access.can('payroll:calculate')
  const canCreateScheme = access.can()
  const [people, setPeople] = useState<StaffOption[]>([])
  const [employeeIds, setEmployeeIds] = useState<number[]>([])
  const [peopleError, setPeopleError] = useState(false)
  const [peopleLoading, setPeopleLoading] = useState(false)
  const loadPeople = useCallback(async () => {
    setPeople([]); setEmployeeIds([]); setPeopleError(false); setPeopleLoading(true)
    try { setPeople(await loadStaffOptions('payroll')) } catch { setPeopleError(true) }
    finally { setPeopleLoading(false) }
  }, [])
  useEffect(() => { if (canCalculate) void loadPeople() }, [canCalculate, loadPeople])
  const confirmations = useRoleConfirm()
  const [schemes, setSchemes] = useState<SalaryScheme[]>([])
  const [selected, setSelected] = useState<SalaryScheme | null>(null)
  const [items, setItems] = useState<SalaryItem[]>([])
  const usesPendingAmounts = amountsVisible && items.some(item =>
    /\b(?:position_salary|meal_allowance|performance_bonus)\b/.test(item.formula ?? ''))
  const amountNotice = '薪资档案中的岗位工资、餐补和绩效奖金目前按 0 元带入公式。请核对实际应发金额，避免少发。方案中另行填写的固定金额不受影响。'
  const [tasks, setTasks] = useState<PayrollTask[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [schemeModal, setSchemeModal] = useState(false)
  const [workCalendars, setWorkCalendars] = useState<SchemeWorkCalendar[] | null>()
  const [calendarReload, setCalendarReload] = useState(0)
  const [itemModal, setItemModal] = useState(false)
  const [editingItem, setEditingItem] = useState<SalaryItem | null>(null)
  const [variables, setVariables] = useState<VariableGroup[] | null>()
  const [catalogReload, setCatalogReload] = useState(0)
  const [problems, setProblems] = useState<ValidateProblem[] | null>(null)
  const [period, setPeriod] = useState<string>(() => {
    const d = new Date()
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
  })
  const [schemeForm] = Form.useForm<SchemeFormValues>()
  const needsWorkCalendar = Form.useWatch('day_count_mode', schemeForm) === 'workdays'
  const workCalendarId = Form.useWatch('work_calendar_id', schemeForm)
  const workCalendarAvailable = workCalendars?.some((calendar) => calendar.id === workCalendarId) ?? false
  const calendarMessage = workCalendars === null ? '工作日历未能读取。'
    : workCalendars?.length === 0 ? '没有可用的工作日历。请联系考勤管理员在考勤设置中维护，再点“重新读取”。'
      : workCalendars && workCalendarId != null && !workCalendarAvailable ? '所选工作日历已不可用，请重新选择。' : ''
  const [itemForm] = Form.useForm()
  const { message: toast } = App.useApp()

  useEffect(() => {
    setWorkCalendars(undefined)
    if (!schemeModal || !canCreateScheme || !needsWorkCalendar) return
    let current = true
    payrollApi.listSchemeWorkCalendars().then((calendars) => {
      if (current) setWorkCalendars(calendars)
    }).catch(() => {
      if (current) setWorkCalendars(null)
    })
    return () => { current = false }
  }, [schemeModal, canCreateScheme, needsWorkCalendar, calendarReload])

  const reloadWorkCalendars = () => {
    setWorkCalendars(undefined)
    setCalendarReload((reload) => reload + 1)
  }

  const selectedId = useRef<number | undefined>(undefined)
  const latestLoad = useRef(0)
  const load = useCallback(async () => {
    const ticket = ++latestLoad.current
    setLoading(true)
    setError(null)
    setProblems(null)
    try {
      const list = await payrollApi.listSchemes()
      if (ticket !== latestLoad.current) return
      const cur = list.find((s) => s.id === selectedId.current) ?? list[0] ?? null
      const [its, ts] = await Promise.all([
        cur ? payrollApi.listItems(cur.id) : Promise.resolve([]),
        payrollApi.listTasks(),
      ])
      if (ticket !== latestLoad.current) return
      selectedId.current = cur?.id
      setSchemes(list)
      setSelected(cur)
      setItems(its)
      setTasks(ts)
    } catch (e) {
      if (ticket === latestLoad.current) setError(e)
    } finally {
      if (ticket === latestLoad.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
    return () => { latestLoad.current += 1 }
  }, [load])

  // 只刷新工资汇总，保留已打开的明细，方便核对补发或扣回结果。
  const refreshTotals = async () => {
    setBusy(true)
    try {
      setTasks(await payrollApi.listTasks())
    } catch {
      setTasks([])
      toast.error('工资合计暂时无法更新，请刷新算薪记录后再核对。')
    } finally {
      setBusy(false)
    }
  }

  const step = useMemo(() => currentStep(selected, tasks), [selected, tasks])

  useEffect(() => {
    if (!amountsVisible) return
    let current = true
    payrollApi.variableCatalog().then((groups) => {
      if (current && isCurrentPage()) setVariables(groups)
    }).catch(() => {
      if (current && isCurrentPage()) setVariables(null)
    })
    return () => { current = false }
  }, [amountsVisible, catalogReload, isCurrentPage])

  const reloadVariables = () => {
    if (!amountsVisible || !isCurrentPage() || variables === undefined) return
    setVariables(undefined)
    setCatalogReload((reload) => reload + 1)
  }

  const createScheme = async (values: SchemeFormValues) => {
    if (!isCurrentPage() || !canCreateScheme) return
    const version = values.version.trim()
    const dayCountMode = values.day_count_mode
    const calendar = dayCountMode === 'workdays'
      ? workCalendars?.find((option) => option.id === values.work_calendar_id)
      : undefined
    if (dayCountMode === 'workdays' && !calendar) return
    setBusy(true)
    try {
      const d = values.effective_from as unknown as {
        format: (f: string) => string
      }
      const created = await payrollApi.createScheme({
        code: String(values.code),
        name: String(values.name),
        ...(version === DEFAULT_SCHEME_VERSION ? {} : { version }),
        effective_from: d
          ? d.format('YYYY-MM-DD')
          : String(values.effective_from),
        description: values.description ? String(values.description) : undefined,
        day_count_mode: dayCountMode,
        daily_work_hours: values.daily_work_hours.trim().replace(/^\./, '0.'),
        ...(calendar ? { work_calendar_id: calendar.id } : {}),
      })
      toast.success('已保存为草稿，请继续添加薪资项。')
      setSchemeModal(false)
      schemeForm.resetFields()
      selectedId.current = created.id
      await load()
    } catch (e) {
      if (dayCountMode === 'workdays' && e instanceof ApiError && e.code === 'PAYROLL_WORK_CALENDAR_UNAVAILABLE') {
        schemeForm.setFieldValue('work_calendar_id', undefined)
        reloadWorkCalendars()
      }
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  /* ---- W11：薪资项修改 / 删除 / 变量点选；W12：变量面板内嵌 + 取消发布 ---- */

  const openItemEdit = (r: SalaryItem) => {
    setEditingItem(r)
    itemForm.setFieldsValue({
      code: r.code, name: r.name, formula: r.formula, item_type: r.item_type, calc_order: r.calc_order, taxable: r.taxable, allow_negative: r.allow_negative === true,
    })
    setItemModal(true)
  }

  const doUnpublish = () => {
    if (!selected) return
    confirmations.confirm({
      title: `取消发布「${selected.name}」？`,
      content: '取消后回到草稿态，可修改薪资项与公式；修改后需重新发布才能算薪。',
      okText: '取消发布',
      okButtonProps: { danger: true },
      cancelText: '返回',
      onOk: async () => {
        setBusy(true)
        try {
          const res = await payrollApi.unpublish(selected.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '取消发布失败')
        } finally {
          setBusy(false)
        }
      },
    })
  }

  const submitItem = async (values: Record<string, unknown>) => {
    if (!isCurrentPage() || !canCreateScheme || !selected || selected.status === 'published') return
    setBusy(true)
    try {
      if (editingItem) {
        const res = await payrollApi.updateItem(selected.id, editingItem.id, {
          name: String(values.name),
          formula: String(values.formula),
          item_type: String(values.item_type),
          calc_order: Number(values.calc_order ?? 0),
          taxable: values.taxable === true,
          allow_negative: values.allow_negative === true,
        })
        toast.success(res.message)
      } else {
        await payrollApi.createItem(selected.id, {
          code: String(values.code).toUpperCase(),
          name: String(values.name),
          formula: String(values.formula),
          item_type: String(values.item_type),
          calc_order: Number(values.calc_order ?? 0),
          taxable: values.taxable === true,
          allow_negative: values.allow_negative === true,
        })
        toast.success('薪资项已添加并即时校验通过')
      }
      setItemModal(false)
      setEditingItem(null)
      itemForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  const removeItem = async (r: SalaryItem) => {
    if (!selected) return
    confirmations.confirm({
      title: `删除薪资项「${r.name}」？`,
      content: '其他工资计算公式正在使用此项目时不能删除，系统会提示需要先修改哪些公式。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const res = await payrollApi.deleteItem(selected.id, r.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const insertVariable = (code: string) => {
    const cur = String(itemForm.getFieldValue('formula') ?? '')
    itemForm.setFieldsValue({ formula: cur ? `${cur} ${code} ` : `${code} ` })
  }

  const codeToLabel = useMemo(() => {
    return new Map(variables?.flatMap((group) => group.items.map((item) => [item.code, item.label] as const)))
  }, [variables])

  const showCatalogStatus = amountsVisible && codeToLabel.size === 0
    && items.some((item) => formulaUsesVariables(item.formula))
  const retryCatalogButton = (
    <Button size="small" onClick={reloadVariables}>重新读取公式名称</Button>
  )

  const doValidate = async () => {
    if (!selected) return
    setBusy(true)
    setProblems(null)
    try {
      const res = await payrollApi.validate(selected.id)
      if (!isCurrentPage() || selectedId.current !== selected.id) return
      if (res.valid) {
        toast.success(res.message)
      } else {
        setProblems(res.problems ?? [])
        toast.error(res.message)
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '公式暂时无法检查，请稍后再试。')
    } finally {
      setBusy(false)
    }
  }

  const doPublish = async () => {
    if (!selected) return
    setBusy(true)
    try {
      const res = await payrollApi.publish(selected.id)
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '发布失败')
    } finally {
      setBusy(false)
    }
  }

  const doCalculate = async () => {
    if (!selected) return
    setBusy(true)
    try {
      if (peopleLoading || peopleError || employeeIds.length === 0) { toast.error('请先读取完整人员名单并选择需要试算的员工。'); return }
      const res = await payrollApi.calculate({
        scheme_id: selected.id,
        employee_ids: employeeIds,
        period,
      })
      toast.success(res.message)
      await load()
    } catch (e) {
      // 缺考勤/缺档案的报错都写了下一步怎么做，完整透出
      toast.error(e instanceof Error ? e.message : '试算失败')
    } finally {
      setBusy(false)
    }
  }

  const doIssuePayslips = (task: PayrollTask) => {
    if (!task.whole_task_visible) return
    confirmations.confirm({
      title: `发放 ${task.period} 的工资条？`,
      content: <Space direction="vertical" size={4}>
        <Text>这条记录共{task.employee_count}人，实发合计¥ {task.total_net ?? '-'}。</Text>
        <Text>确认后，员工可在员工中心查看自己的工资条。已经发过的不会重复发放。</Text>
      </Space>,
      okText: '确认发放',
      onOk: async () => {
        setBusy(true)
        try {
          const result = await payrollApi.issueTaskPayslips(task.id)
          toast.success(result.message)
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '工资条发放未完成，请稍后重试')
        } finally {
          setBusy(false)
        }
      },
    }, 'payroll:issue_payslip')
  }

  const doLock = (task: PayrollTask) => {
    if (!task.whole_task_visible) return
    confirmations.confirm({
      title: `锁定 ${task.period} 的工资？`,
      content: (
        <Space direction="vertical" size={4}>
          <Text>锁定后，本期工资将计入个税累计记录。</Text>
          <Text type="secondary">
            员工下月工资尚未开始试算时，薪资专员可按人重开。补发或扣回可登记调整单。原工资记录保留，付款需另行核对。
          </Text>
        </Space>
      ),
      okText: '确认锁定',
      okButtonProps: { danger: true },
      onOk: async () => {
        setBusy(true)
        try {
          const res = await payrollApi.lock(task.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          if (e instanceof ApiError && e.code === 'PAYROLL_SICK_LEAVE_REVIEW_REQUIRED') {
            toast.error(`${e.message} 请在工资明细核对病假工资，用原方案、月份和人员重新试算后再锁定。`)
          } else {
            const rejected = e instanceof ApiError && e.status >= 400 && e.status < 500 && !isWriteResultUnconfirmed(e)
            toast.error(rejected ? e.message : '暂时无法确认工资是否锁定。请刷新算薪记录，确认仍未锁定后再试。')
          }
        } finally {
          setBusy(false)
        }
      },
    }, 'payroll:lock')
  }

  const itemColumns: ColumnsType<SalaryItem> = [
    { title: '顺序', dataIndex: 'calc_order', width: 60 },
    { title: '编码', dataIndex: 'code', width: 120 },
    { title: '名称', dataIndex: 'name', width: 140 },
    {
      title: '公式', dataIndex: 'formula',
      render: (formula: string | null) => {
        if (!amountsVisible || formula === '***') return '***'
        if (!formula) return null
        const copyable = { text: formula, tooltips: ['复制原公式', '已复制原公式'] }
        if (codeToLabel.size === 0 && formulaUsesVariables(formula)) {
          return <Popover trigger="click" content={<Text code copyable={copyable}>{formula}</Text>}>
            <Button type="link" size="small">查看原公式</Button>
          </Popover>
        }
        const label = formula.replace(/\b[A-Za-z_][A-Za-z0-9_]*\b/g, (code) => codeToLabel.get(code) ?? code)
        return <Tooltip title={formula}>
          <Text code copyable={copyable}>{label}</Text>
        </Tooltip>
      },
    },
    {
      title: '类型', dataIndex: 'item_type', width: 90,
      render: (t: string) => (
        <Tag>{t === 'income' ? '收入' : t === 'deduction' ? '扣款' : t === 'tax' ? '计税' : '统计'}</Tag>
      ),
    },
    {
      title: '计税', dataIndex: 'taxable', width: 70,
      render: (t: boolean) => (t ? '是' : '否'),
    },
    {
      title: '操作', key: 'actions', width: 130,
      render: (_, r: SalaryItem) =>
        selected?.status === 'published' ? (
          <Text type="secondary" style={{ fontSize: 12 }}>已发布锁定</Text>
        ) : (
          <Space size={4}>
            <RoleButton
              size="small" type="link" icon={<EditOutlined />}
              onClick={() => openItemEdit(r)}
            />
            <RoleButton
              size="small" type="link" danger icon={<DeleteOutlined />}
              onClick={() => void removeItem(r)}
            />
          </Space>
        ),
    },
  ]

  const taskColumns: ColumnsType<PayrollTask> = [
    { title: '期间', dataIndex: 'period', width: 100, render: (period: string, task: PayrollTask) => (
      <Space direction="vertical" size={0}>
        <Text>{period}</Text>
        {task.reopen_followup && <Text type="secondary">补算批次</Text>}
      </Space>
    ) },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (s: string, task: PayrollTask) => <Space direction="vertical"><StatusTag status={s} />{task.attendance_needs_refresh && <Text type="danger">{task.attendance_message}</Text>}</Space>,
    },
    { title: '人数', dataIndex: 'employee_count', width: 80 },
    {
      title: '实发合计', dataIndex: 'total_net',
      render: (v: string | null) => (v == null ? '-' : `¥ ${v}`),
    },
    {
      title: '个税合计', dataIndex: 'total_tax',
      render: (v: string | null) => (v == null ? '-' : `¥ ${v}`),
    },
    {
      title: '操作', width: 170,
      render: (_, t) => {
        const partiallyVisibleLocked = t.status === 'locked' && t.whole_task_visible === false
        return <Space direction="vertical" size={0}>
          {partiallyVisibleLocked
            ? canReopen && <ScopedPayrollReopen key={t.id} taskId={t.id} period={t.period} />
            : <TaskSalaryReview task={t} refreshTotals={refreshTotals} />}
          {t.status === 'calculated' && t.whole_task_visible ? (
            <RoleButton permission="payroll:lock" size="small" danger onClick={() => doLock(t)}>
              锁定
            </RoleButton>
          ) : t.status === 'locked' ? (
            <Space direction="vertical" size={4}>
              <Text type="secondary">已锁定</Text>
              {t.whole_task_visible && <>
                <Text type="secondary">{t.locked_by_login ? '锁定账号：' + t.locked_by_login : '历史记录未登记锁定账号'}</Text>
                {t.locked_at && <Text type="secondary">锁定时间：{dayjs(t.locked_at).format('YYYY-MM-DD HH:mm')}</Text>}
                <BankExportButton key={t.id} task={t} />
                <RoleButton permission="payroll:issue_payslip" size="small" disabled={busy} onClick={() => doIssuePayslips(t)}>
                  发放工资条
                </RoleButton>
              </>}
            </Space>
          ) : null}
        </Space>
      },
    },
  ]

  if (loading) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="薪资管理" />
        <LoadingSkeleton />
      </div>
    )
  }
  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="薪资管理" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="薪资管理"
        description="发布薪资方案后，按月试算并核对工资。锁定后如有差错，请在工资明细中核对能否按人重开，或办理工资调整。"
      />
      <Space wrap>
        <PayrollTaxPanel />
        <DeclarationExportButton kind="tax" period={period} />
      </Space>
      {amountsVisible && access.can('payroll:read') && <SecondmentPayrollPanel period={period} canEdit={access.can('payroll:write')} />}
      {!amountsVisible && <Alert type="info" showIcon style={{ marginBottom: 16 }}
        message="当前账号可查看工资处理情况，金额、公式和个人计算依据以“***”显示。如需试算、锁定或发放，请联系管理员调整角色设置。" />}

      <Card style={{ marginBottom: 16 }}>
        <Steps
          size="small"
          current={step}
          items={[
            { title: '配置方案', description: '薪资项与公式' },
            { title: '检查并发布', description: '先检查工资公式' },
            { title: '按月试算', description: '可反复执行' },
            { title: '锁定', description: '金额定稿' },
          ]}
        />
      </Card>

      <Space style={{ marginBottom: 16 }} wrap>
        <Select
          style={{ width: 280 }}
          aria-label="选择薪资方案"
          disabled={busy}
          placeholder="选择薪资方案"
          value={selected?.id}
          onChange={(id) => { selectedId.current = id; void load() }}
          options={schemes.map((s) => ({
            value: s.id,
            label: `${s.name}（${s.version}）`,
          }))}
        />
        <RoleButton icon={<PlusOutlined />} onClick={() => setSchemeModal(true)}>
          新建方案
        </RoleButton>
        {selected && (
          <>
            {selected.status !== 'published' && (
              <RoleButton icon={<PlusOutlined />} onClick={() => setItemModal(true)}>
                添加薪资项
              </RoleButton>
            )}
            <RoleButton onClick={doValidate} loading={busy}>
              检查公式
            </RoleButton>
            {selected.status !== 'published' && (
              <RoleButton type="primary" onClick={doPublish} loading={busy}>
                发布方案
              </RoleButton>
            )}
            {selected.status === 'published' && (
              <RoleButton danger onClick={doUnpublish} loading={busy}>
                取消发布
              </RoleButton>
            )}
          </>
        )}
        <RoleButton permission="payroll:read" aria-label="刷新算薪记录" title="刷新算薪记录" icon={<ReloadOutlined />} onClick={load} />
      </Space>

      {selected && usesPendingAmounts && <Alert type="warning" showIcon
        message="请在试算和锁定前核对工资项目" description={amountNotice} />}

      {problems && problems.length > 0 && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          message={`请修改工资公式（${problems.length} 处）`}
          description={problems.map((p, i) => (
            <div key={i}>
              {p.code !== '-' && <Text strong>{p.name}（{p.code}） </Text>}{p.message}
            </div>
          ))}
          closable
          onClose={() => setProblems(null)}
        />
      )}

      {selected ? (
        <>
          <Card title={`方案：${selected.name}`} style={{ marginBottom: 16 }}>
            <Descriptions size="small" column={3}>
              <Descriptions.Item label="编码">{selected.code}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <StatusTag status={selected.status} />
              </Descriptions.Item>
              <Descriptions.Item label="生效日期">
                {selected.effective_from}
              </Descriptions.Item>
              <Descriptions.Item label="工资折算方式">
                {DAY_COUNT_LABELS[selected.day_count_mode ?? DEFAULT_DAY_COUNT_MODE] ?? '请核对方案'}
              </Descriptions.Item>
              <Descriptions.Item label="每日标准工时">
                {selected.daily_work_hours ?? DEFAULT_DAILY_WORK_HOURS} 小时
              </Descriptions.Item>
              {selected.day_count_mode === 'workdays' && <Descriptions.Item label="工作日历">
                {selected.work_calendar_name || (selected.work_calendar_id ? `日历编号 ${selected.work_calendar_id}` : '请核对方案')}
              </Descriptions.Item>}
            </Descriptions>
            {showCatalogStatus && <Alert
              type={variables === undefined ? 'info' : 'warning'}
              showIcon
              message={variables === undefined ? '正在读取公式中的中文项目名称。'
                : variables === null ? '暂时无法读取公式中的中文项目名称。' : '没有可用的公式中文项目名称。'}
              description={variables === undefined ? undefined : '可查看原公式，也可以重新读取中文名称。'}
              action={variables === undefined ? undefined : retryCatalogButton}
              style={{ marginTop: 12 }}
            />}
            <Table
              rowKey="id"
              size="small"
              style={{ marginTop: 12 }}
              columns={itemColumns}
              dataSource={items}
              pagination={false}
              locale={{ emptyText: '该方案还没有薪资项目，请联系薪资专员核对。' }}
            />
          </Card>

          <Card
            title="按月算薪"
            extra={
              selected.status === 'published' && (
                <Space>
                  <DatePicker
                    picker="month"
                    value={dayjs(`${period}-01`)}
                    onChange={(d) => {
                      if (d) setPeriod(d.format('YYYY-MM'))
                    }}
                    allowClear={false}
                  />
                  {canCalculate && <Space direction="vertical">
                    <Select mode="multiple" aria-label="选择试算员工" placeholder="选择需要试算的员工" style={{minWidth:220}} loading={peopleLoading} disabled={peopleLoading || peopleError} value={employeeIds} onChange={setEmployeeIds} options={people.map(p=>({value:p.id,label:`${p.employee_no} ${p.name}`}))} optionFilterProp="label" />
                    {peopleError && <span>人员名单未读完整，<RoleButton permission="payroll:calculate" onClick={loadPeople}>重新读取人员</RoleButton></span>}
                  </Space>}
                  <RoleButton permission="payroll:calculate" disabled={peopleLoading || peopleError || employeeIds.length === 0} type="primary" loading={busy} onClick={doCalculate}>
                    试算 {period}
                  </RoleButton>
                </Space>
              )
            }
          >
            {selected.status !== 'published' ? (
              <Alert
                type="info"
                showIcon
                message="方案尚未发布"
                description="请先检查公式并发布方案，再试算工资。"
              />
            ) : (
              <>
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="试算可以反复执行"
                  description="结果不会重复累加，改完考勤或薪资档案后重新试算即可覆盖草稿；确认无误后再锁定。"
                />
                <Table
                  rowKey="id"
                  size="small"
                  columns={taskColumns}
                  dataSource={tasks}
                  pagination={false}
                  locale={{ emptyText: '还没有算薪记录' }}
                />
              </>
            )}
          </Card>
        </>
      ) : (
        <Card>
          <Alert
            type="info"
            showIcon
            icon={<CheckCircleOutlined />}
            message="从新建方案开始"
            description="一个方案 = 一套薪资项与公式（如基本工资、加班费、全勤扣款）。先建方案，再加薪资项。"
          />
        </Card>
      )}

      <RoleModal
        title="新建薪资方案"
        open={schemeModal}
        onCancel={() => {
          schemeForm.resetFields(['version', 'day_count_mode', 'work_calendar_id', 'daily_work_hours'])
          setSchemeModal(false)
        }}
        onOk={() => schemeForm.submit()}
        okButtonProps={{ disabled: needsWorkCalendar && !workCalendarAvailable }}
        confirmLoading={busy}
        okText="创建"
      >
        <Form form={schemeForm} layout="vertical" onFinish={createScheme}
          initialValues={{
            version: DEFAULT_SCHEME_VERSION,
            day_count_mode: DEFAULT_DAY_COUNT_MODE,
            daily_work_hours: DEFAULT_DAILY_WORK_HOURS,
          }}>
          <Form.Item
            name="code"
            label="方案编码"
            rules={[
              { required: true, message: '请输入编码' },
              { pattern: /^[A-Za-z0-9_-]+$/, message: '方案编码只能用英文字母、数字、短横线（-）和下划线（_）。' },
            ]}
          >
            <Input placeholder="如 MONTHLY-STD" />
          </Form.Item>
          <Form.Item name="version" label="方案版本"
            extra="同一方案编码可以保存不同版本，例如 v2。"
            rules={[
              { required: true, whitespace: true, message: '请输入方案版本。' },
              { validator: async (_, value?: string) => {
                if ([...(value?.trim() ?? '')].length > 16) throw new Error('方案版本最多填写 16 个字符。')
              } },
            ]}>
            <Input />
          </Form.Item>
          <Form.Item
            name="name"
            label="方案名称"
            rules={[{ required: true, message: '请输入名称' }]}
          >
            <Input placeholder="如 标准月薪方案" />
          </Form.Item>
          <Form.Item
            name="effective_from"
            label="生效日期"
            rules={[{ required: true, message: '请选择生效日期' }]}
          >
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="day_count_mode" label="工资折算方式"
            extra="自然天数、工作日天数和排班天数按本次考勤起止日期计算。"
            rules={[{ required: true, message: '请选择工资折算方式' }]}>
            <Select disabled={busy} options={Object.entries(DAY_COUNT_LABELS).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          {needsWorkCalendar && <>
            <Form.Item name="work_calendar_id" label="工作日历" preserve={false}
              extra="按所选工作日历计算，包含已维护的节假日和调休。"
              rules={[{ required: true, message: '请选择工作日历' }]}>
              <Select loading={workCalendars === undefined} disabled={busy || !workCalendars?.length}
                placeholder="请选择工作日历" options={workCalendars?.map(({ id, name }) => ({ value: id, label: name }))} />
            </Form.Item>
            {calendarMessage && <Alert showIcon type="warning" message={calendarMessage}
              action={<RoleButton size="small" disabled={busy} onClick={reloadWorkCalendars}>重新读取</RoleButton>} />}
          </>}
          <Form.Item name="daily_work_hours" label="每日标准工时"
            extra="用于计算时薪和按时薪计发的加班费。已锁定工资保留原计算结果。"
            rules={[
              { required: true, whitespace: true, message: '请输入每日标准工时。' },
              { validator: async (_, value?: string) => {
                const hours = value?.trim()
                const numericHours = Number(hours)
                if (hours && (!/^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/.test(hours) || numericHours <= 0 || numericHours > 24)) {
                  throw new Error('每日标准工时须大于 0 且不超过 24 小时，最多两位小数。')
                }
              } },
            ]}>
            <Input inputMode="decimal" suffix="小时" disabled={busy} />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </RoleModal>

      <RoleModal
        title={editingItem ? `修改薪资项：${editingItem.name}` : `添加薪资项 → ${selected?.name ?? ''}`}
        open={itemModal}
        onCancel={() => { setItemModal(false); setEditingItem(null); itemForm.resetFields() }}
        onOk={() => itemForm.submit()}
        confirmLoading={busy}
        okText={editingItem ? '保存' : '添加'}
        width={640}
      >
        <Form form={itemForm} layout="vertical" onFinish={submitItem}>
          <Space size={12}>
            <Form.Item
              name="code"
              label="编码"
              rules={[
                { required: !editingItem, message: '必填' },
                { pattern: /^[A-Za-z][A-Za-z0-9_]*$/, message: '字母开头，仅限字母数字下划线' },
              ]}
              extra={editingItem ? '编号不可修改，工资公式仍在使用此编号' : undefined}
            >
              <Input placeholder="BASE" disabled={!!editingItem} />
            </Form.Item>
            <Form.Item
              name="name"
              label="名称"
              rules={[{ required: true, message: '必填' }]}
            >
              <Input placeholder="基本工资" />
            </Form.Item>
          </Space>
          <Form.Item
            name="formula"
            label="工资公式"
            rules={[{ required: true, whitespace: true, message: '请填写工资公式或固定金额。' }]}
            extra="点击下方项目可填入编号。也可以填写固定金额，或用已有薪资项的编号计算。"
          >
            <Input.TextArea
              rows={2}
              placeholder="例如 base_salary * attendance_factor"
            />
          </Form.Item>
          {/* W12 用户反馈①：变量目录内嵌编辑界面（左表右变量 + 搜索） */}
          {amountsVisible && <Alert type="warning" showIcon message={amountNotice} />}
          {amountsVisible && (variables === undefined ? <Text>正在读取可填入公式的工资项目。</Text>
            : variables === null ? <Alert
                type="warning"
                showIcon
                message="暂时无法读取工资项目，可以手动填写公式。"
                action={retryCatalogButton}
              />
              : <VariablePanel variables={variables} onInsert={insertVariable} />)}
          <Space size={12}>
            <Form.Item name="item_type" label="类型" initialValue="income">
              <Select
                style={{ width: 120 }}
                options={[
                  { value: 'income', label: '收入项' },
                  { value: 'deduction', label: '扣款项' },
                  { value: 'statistical', label: '统计（不进合计）' },
                ]}
              />
            </Form.Item>
            <Form.Item
              name="calc_order"
              label="计算顺序"
              initialValue={10}
            >
              <InputNumber min={0} max={9999} style={{ width: 100 }} />
            </Form.Item>
          </Space>
          <Form.Item name="allow_negative" valuePropName="checked" initialValue={false}
            extra="病假工资差额请单独设为收入项，公式只选“病假工资差额”，并勾选此项。原方案多算时会扣回差额。">
            <Checkbox>允许金额为负数</Checkbox>
          </Form.Item>
          <Form.Item name="taxable" valuePropName="checked" initialValue={true} extra="收入项勾选后计入个税收入。已核定旷工引起的扣款部分，勾选后在计算个税前扣除，不勾选按税后扣款处理；其他扣款沿用原口径。请按公司已核对的政策设置，系统不自动认定免税资格。">
            <Checkbox>计入工资个税</Checkbox>
          </Form.Item>
        </Form>
      </RoleModal>

      {/* W12：变量面板（左侧来源表 / 右侧变量列表 / 顶部搜索） */}
    </div>
  )
}

/** 变量面板（左侧来源表 / 右侧变量列表 / 顶部搜索）—— 分组顺序由后端保证。 */

function VariablePanel({ variables, onInsert }: {
  variables: VariableGroup[]
  onInsert: (code: string) => void
}) {
  const [selectedGroup, setSelectedGroup] = useState<string>('')
  const [search, setSearch] = useState('')

  useEffect(() => {
    if (variables.length && !selectedGroup) setSelectedGroup(variables[0].group)
  }, [variables, selectedGroup])

  const flat = useMemo(
    () => variables.flatMap((g) => g.items.map((v) => ({ ...v, group: g.group }))),
    [variables],
  )

  // 搜索命中：跨全部组；未搜索：显示选中组的变量
  const shown = search.trim()
    ? flat.filter((v) =>
        v.label.toLowerCase().includes(search.trim().toLowerCase())
        || v.code.toLowerCase().includes(search.trim().toLowerCase()))
    : flat.filter((v) => v.group === selectedGroup)

  return (
    <div style={{ border: '1px solid #f0f0f0', borderRadius: 6, marginBottom: 16 }}>
      <div style={{ padding: '8px 12px 0' }}>
        <Input
          placeholder="按项目名称或编号搜索，例如“加班”"
          prefix={<SearchOutlined style={{ color: '#bfbfbf' }} />}
          allowClear
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          size="small"
        />
      </div>
      <div style={{ display: 'flex', height: 220 }}>
        <div
          style={{
            width: 128, borderRight: '1px solid #f0f0f0', overflowY: 'auto',
            padding: 6,
          }}
        >
          {variables.map((g) => (
            <div
              key={g.group}
              onClick={() => { setSelectedGroup(g.group); setSearch('') }}
              style={{
                padding: '6px 8px', borderRadius: 4, cursor: 'pointer', fontSize: 12,
                background: !search.trim() && g.group === selectedGroup ? '#e6f4ff' : undefined,
                color: !search.trim() && g.group === selectedGroup ? '#1677ff' : undefined,
                fontWeight: !search.trim() && g.group === selectedGroup ? 600 : 400,
              }}
            >
              {g.group}
              <Text type="secondary" style={{ fontSize: 11, marginLeft: 4 }}>{g.items.length}</Text>
            </div>
          ))}
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: 6 }}>
          {shown.length === 0 && (
            <Text type="secondary" style={{ fontSize: 12, padding: 8 }}>
              {search ? '没有找到该项目' : '暂无可选项目，可手动填写公式'}
            </Text>
          )}
          {shown.map((v) => (
            <div
              key={v.code}
              onClick={() => onInsert(v.code)}
              title={`点击插入 ${v.code}`}
              style={{
                display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                padding: '5px 8px', borderRadius: 4, cursor: 'pointer', fontSize: 12,
              }}
              onMouseEnter={(e) => (e.currentTarget.style.background = '#f5f5f5')}
              onMouseLeave={(e) => (e.currentTarget.style.background = '')}
            >
              <span>{v.label}</span>
              <Text type="secondary" code style={{ fontSize: 11 }}>{v.code}</Text>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
