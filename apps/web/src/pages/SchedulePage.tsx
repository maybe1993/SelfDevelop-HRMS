import { LeaveProofField, LeaveProofDownload } from '../components/LeaveProofFields'
import { useCurrentPage } from '../utils/use-current-page'
import { accessSignature, canAccess } from '../utils/role-access'
import type { CurrentUser } from '../api/client'
import { SchedulePeriodWarnings } from '../components/SchedulePeriodWarnings'
/**
 * 排班与请假管理页。排班、节假日和假期类型使用考勤权限，请假记录使用请假权限。
 *
 * Tab 1 排班计划：按员工批量排班（指定区间逐日选班次）+ 倒班循环
 *   （做一休一 / 做六休一 / 三班倒等，选周期与班次序列一键生成）
 * Tab 2 节假日调休：年度法定节假日 + 调休补班日维护（重算时决定当日性质）
 * Tab 3 请假记录：HR 代录请假（生效后联动考勤重算：请假不算旷工）
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Button, Card, DatePicker, Form, Input, InputNumber, Modal, Select, Space,
  Table, Tabs, Tag, Typography,
} from 'antd'
import { ReloadOutlined, PlusOutlined, DeleteOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import {
  LEAVE_STATUS_META, scheduleApi,
  type EmployeeLite, type HolidayItem, type LeaveItem, type ScheduleItem,
  type ShiftOption,
} from '../api/schedule'
import { ScheduleWeeklyWarnings } from '../components/ScheduleWeeklyWarnings'
import { ScheduleChangeRequest } from '../components/ScheduleChangeRequest'
import { GroupDefaultSchedule } from '../components/GroupDefaultSchedule'
import { schedulingApi, type LeaveTypeConfig } from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

/* ---------------- Tab 1：排班计划 ---------------- */

function ScheduleTab({ onChanged, canWrite, canRecalculate, canExport }: { onChanged: () => void; canWrite: boolean; canRecalculate: boolean; canExport: boolean }) {
  const isCurrentPage = useCurrentPage()
  const [rows, setRows] = useState<ScheduleItem[]>([])
  const [exporting, setExporting] = useState(false)
  const [warningRefresh, setWarningRefresh] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [month, setMonth] = useState(dayjs())
  const [employees, setEmployees] = useState<EmployeeLite[]>([])
  const [shifts, setShifts] = useState<ShiftOption[]>([])
  const [assignOpen, setAssignOpen] = useState(false)
  const [groupOpen, setGroupOpen] = useState(false)
  const [cycleOpen, setCycleOpen] = useState(false)
  const [changeRow, setChangeRow] = useState<ScheduleItem | null>(null)
  const [assignForm] = Form.useForm()
  const [cycleForm] = Form.useForm()
  const { message: toast } = App.useApp()
  const loadSequence = useRef(0)
  const writable = useRef(canWrite)
  writable.current = canWrite
  const clearConfirm = useRef<ReturnType<typeof Modal.confirm> | null>(null)
  const recalculateConfirm = useRef<ReturnType<typeof Modal.confirm> | null>(null)
  const recalculateAllowed = useRef(canRecalculate)
  recalculateAllowed.current = canRecalculate
  useEffect(() => {
    if (!canWrite) {
      setAssignOpen(false); setGroupOpen(false); setCycleOpen(false); setChangeRow(null)
      assignForm.resetFields(); cycleForm.resetFields(); clearConfirm.current?.destroy()
    }
  }, [canWrite, assignForm, cycleForm])
  useEffect(() => { if (!canRecalculate) recalculateConfirm.current?.destroy() }, [canRecalculate])
  useEffect(() => () => { clearConfirm.current?.destroy(); recalculateConfirm.current?.destroy() }, [])

  const load = useCallback(async () => {
    const sequence = ++loadSequence.current
    setLoading(true)
    setError(null)
    setRows([]); setEmployees([]); setShifts([])
    const start = month.startOf('month').format('YYYY-MM-DD')
    const end = month.endOf('month').format('YYYY-MM-DD')
    try {
      const [sched, emp, sh] = await Promise.all([
        scheduleApi.listSchedule({ start_date: start, end_date: end }),
        scheduleApi.employees(),
        scheduleApi.shifts(),
      ])
      if (sequence !== loadSequence.current) return
      setRows(sched.items)
      setWarningRefresh(x => x + 1)
      setEmployees([...new Map([...emp.items, ...(sched.borrowed_employees ?? [])].map(person => [person.id, person])).values()])
      setShifts(sh)
    } catch (e) {
      if (sequence === loadSequence.current) setError(e)
    } finally {
      if (sequence === loadSequence.current) setLoading(false)
    }
  }, [month])

  useEffect(() => { void load(); return () => { loadSequence.current++ } }, [load])

  const exportMonth = async () => {
    if (!isCurrentPage() || !canExport || exporting) return
    const selectedMonth = month.format('YYYY-MM')
    setExporting(true)
    try {
      const { blob } = await scheduleApi.exportMonth(selectedMonth)
      if (!isCurrentPage()) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = selectedMonth + ' 员工排班.xlsx'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 2500)
    } catch (error) {
      if (isCurrentPage()) toast.error(error instanceof Error ? error.message : '排班暂时无法导出，请刷新后重试。')
    } finally {
      if (isCurrentPage()) setExporting(false)
    }
  }

  const submitAssign = async () => {
    if (!writable.current) return
    try {
      const v = await assignForm.validateFields()
      if (!isCurrentPage()) return
      if (!writable.current) return
      const start: Dayjs = v.range[0]
      const end: Dayjs = v.range[1]
      const items: { employee_id: number; work_date: string; shift_id: number }[] = []
      for (const empId of v.employee_ids) {
        let d = start
        while (d.isBefore(end) || d.isSame(end, 'day')) {
          items.push({ employee_id: empId, work_date: d.format('YYYY-MM-DD'), shift_id: v.shift_id })
          d = d.add(1, 'day')
        }
      }
      const res = await scheduleApi.assign(items)
      if (!isCurrentPage()) return
      toast.success(res.message)
      setAssignOpen(false)
      onChanged()
      await load()
    } catch (e) {
      if (isCurrentPage() && e instanceof Error) toast.error(e.message)
    }
  }

  const submitCycle = async () => {
    if (!writable.current) return
    try {
      const v = await cycleForm.validateFields()
      if (!isCurrentPage()) return
      if (!writable.current) return
      const pattern: (number | null)[] = (v.pattern_values as string[])
        .map((s) => (s === 'rest' ? null : Number(s)))
      const res = await scheduleApi.cycle({
        employee_ids: v.employee_ids,
        anchor_date: v.anchor_date.format('YYYY-MM-DD'),
        end_date: v.end_date.format('YYYY-MM-DD'),
        pattern,
      })
      if (!isCurrentPage()) return
      toast.success(res.message)
      setCycleOpen(false)
      onChanged()
      await load()
    } catch (e) {
      if (isCurrentPage() && e instanceof Error) toast.error(e.message)
    }
  }

  const clearMonth = async () => {
    if (!isCurrentPage() || !writable.current) return
    clearConfirm.current = Modal.confirm({
      title: `清空 ${month.format('YYYY-MM')} 全部排班？`,
      content: '清空后这些日期将不能重算。请重新安排班次；休息日也要安排休息班。',
      okText: '清空', okType: 'danger', cancelText: '取消',
      onOk: async () => {
        if (!isCurrentPage() || !writable.current) return
        try {
          const res = await scheduleApi.clear({
            start_date: month.startOf('month').format('YYYY-MM-DD'),
            end_date: month.endOf('month').format('YYYY-MM-DD'),
          })
          if (!isCurrentPage()) return
          toast.success(res.message)
          onChanged()
          await load()
        } catch (e) {
          if (isCurrentPage()) toast.error(e instanceof Error ? e.message : '操作失败')
        }
      },
    })
  }

  const empName = (id: number) =>
    employees.find((e) => e.id === id)?.name ?? `#${id}`

  const recalculateDay = (row: ScheduleItem) => {
    if (!isCurrentPage() || !recalculateAllowed.current) return
    recalculateConfirm.current?.destroy()
    recalculateConfirm.current = Modal.confirm({
      title: '重算当天考勤？',
      content: `${row.employee_name ?? empName(row.employee_id)} · ${row.work_date}`,
      okText: '开始重算', cancelText: '取消',
      onOk: async () => {
        if (!isCurrentPage() || !recalculateAllowed.current) return
        try {
          const result = await schedulingApi.recalculate({ employee_ids: [row.employee_id],
            start_date: row.work_date, end_date: row.work_date })
          if (!isCurrentPage()) return
          toast.success(result.message)
          await load()
        } catch (e) {
          if (isCurrentPage()) toast.error(e instanceof Error ? e.message : '暂时无法重算当天考勤。')
        }
      },
    })
  }

  const columns: ColumnsType<ScheduleItem> = [
    { title: '日期', dataIndex: 'work_date', width: 110 },
    {
      title: '员工', dataIndex: 'employee_id', width: 140,
      render: (v: number, row) => row.employee_name ?? empName(v),
    },
    { title: '班次', dataIndex: 'shift_name', width: 130 },
    {
      title: '班次编码', dataIndex: 'shift_code', width: 100,
      render: (v: string | null) => (v ? <Tag>{v}</Tag> : '—'),
    },
    {
      title: '来源', dataIndex: 'source', width: 90,
      render: (v: string) => (
        <Tag color={v === 'cycle' ? 'blue' : v === 'import' ? 'purple' : 'default'}>
          {{ manual: '手工', cycle: '循环', import: '导入', approval: '调班已批准' }[v] ?? v}
        </Tag>
      ),
    },
  ]

  if (canWrite && rows.some(row => row.schedule_change_approval_required)) {
    columns.push({
      title: '调班', key: 'schedule_change', width: 100,
      render: (_, row) => row.schedule_change_approval_required
        ? <Button size="small" onClick={() => setChangeRow(row)}>申请调班</Button>
        : null,
    })
  }
  if (canRecalculate) {
    columns.push({ title: '考勤', key: 'attendance', width: 100,
      render: (_, row) => <Button size="small" onClick={() => recalculateDay(row)}>重算当天</Button> })
  }

  if (loading && rows.length === 0) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        <DatePicker.MonthPicker
          value={month}
          onChange={(v) => v && setMonth(v)}
          allowClear={false}
        />
        {canWrite && <><Button type="primary" icon={<PlusOutlined />} onClick={() => { if (!canWrite) return; assignForm.resetFields(); setAssignOpen(true) }}>
          批量排班
        </Button>
        <Button onClick={() => setGroupOpen(true)}>按分组补排</Button>
        <Button onClick={() => { if (!canWrite) return; cycleForm.resetFields(); setCycleOpen(true) }}>
          倒班循环排班
        </Button>
        <Button danger icon={<DeleteOutlined />} onClick={() => void clearMonth()}>
          清空本月
        </Button></>}
        {canExport && <Button loading={exporting} onClick={() => void exportMonth()}>导出本月排班</Button>}
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
      </Space>
      <Alert
        type="info" showIcon style={{ marginBottom: 12 }}
        message="排班后请到「考勤工作台」点「重新计算」，日考勤将按每人每天的班次计算（含跨日班次与请假联动）。"
      />
      <SchedulePeriodWarnings start={month.startOf('month').format('YYYY-MM-DD')} end={month.endOf('month').format('YYYY-MM-DD')} refresh={warningRefresh} />
      <ScheduleWeeklyWarnings start={month.startOf('month').format('YYYY-MM-DD')} end={month.endOf('month').format('YYYY-MM-DD')} refresh={warningRefresh} />
      {canWrite && changeRow && <ScheduleChangeRequest row={changeRow} shifts={shifts}
        employeeName={empName(changeRow.employee_id)} onClose={() => setChangeRow(null)}
        onSaved={() => { setChangeRow(null); void load() }} />}
      {canWrite && groupOpen && <GroupDefaultSchedule employees={employees} onClose={() => setGroupOpen(false)}
        onSaved={() => { setGroupOpen(false); onChanged(); void load() }} />}
      <Table
        size="small" rowKey={(r) => `${r.employee_id}-${r.work_date}`}
        columns={columns}
        dataSource={rows}
        pagination={{ pageSize: 50, showTotal: (t) => `共 ${t} 条排班` }}
      />

      <Modal
        title="批量排班（区间逐日）"
        open={assignOpen && canWrite}
        onOk={() => void submitAssign()}
        onCancel={() => setAssignOpen(false)}
        okText="保存"
        destroyOnClose
      >
        <Form form={assignForm} layout="vertical">
          <Form.Item name="employee_ids" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
            <Select
              mode="multiple" showSearch optionFilterProp="label"
              placeholder="支持多选"
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
            />
          </Form.Item>
          <Form.Item name="range" label="日期区间" rules={[{ required: true, message: '请选择区间' }]}>
            <DatePicker.RangePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="shift_id" label="班次" rules={[{ required: true, message: '请选择班次' }]}>
            <Select
              options={shifts.map((s) => ({
                value: s.id,
                label: `${s.name}（${s.code}${s.crosses_midnight ? ' · 跨日' : ''}）`,
              }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="倒班循环排班"
        open={cycleOpen && canWrite}
        onOk={() => void submitCycle()}
        onCancel={() => setCycleOpen(false)}
        okText="生成"
        destroyOnClose
      >
        <Alert
          type="info" style={{ marginBottom: 12 }}
          message="常见倒班：做一休一=[早班,休]；做六休一=[早×6,休]；两班倒=[早班,早班,夜班,夜班,休,休]"
        />
        <Form form={cycleForm} layout="vertical">
          <Form.Item name="employee_ids" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
            <Select
              mode="multiple" showSearch optionFilterProp="label"
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
            />
          </Form.Item>
          <Form.Item name="anchor_date" label="起始日" rules={[{ required: true, message: '请选择起始日' }]}>
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="end_date" label="结束日" rules={[{ required: true, message: '请选择结束日' }]}>
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="pattern_values"
            label="周期序列（第 1 天、第 2 天…循环）"
            rules={[{ required: true, message: '请配置周期' }]}
          >
            <Select
              mode="tags"
              placeholder="输入班次编码或 rest 表示休息，如：STD,STD,NIGHT,rest"
              tokenSeparators={[',']}
            />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

/* ---------------- Tab 2：节假日调休 ---------------- */

function HolidayTab({ canWrite }: { canWrite: boolean }) {
  const isCurrentPage = useCurrentPage()
  const [rows, setRows] = useState<HolidayItem[]>([])
  const [year, setYear] = useState(dayjs().year())
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await scheduleApi.holidays(year))
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [year])

  useEffect(() => { void load() }, [load])

  useEffect(() => { if (!canWrite) { setOpen(false); form.resetFields() } }, [canWrite, form])
  const writable = useRef(canWrite)
  writable.current = canWrite

  const submit = async () => {
    if (!writable.current) return
    try {
      const v = await form.validateFields()
      if (!isCurrentPage()) return
      if (!writable.current) return
      const range: [Dayjs, Dayjs] = v.range
      const items: { holiday_date: string; kind: 'holiday' | 'workday'; name?: string }[] = []
      let d = range[0]
      while (d.isBefore(range[1]) || d.isSame(range[1], 'day')) {
        items.push({
          holiday_date: d.format('YYYY-MM-DD'),
          kind: v.kind,
          name: v.name || undefined,
        })
        d = d.add(1, 'day')
      }
      const res = await scheduleApi.upsertHolidays(items)
      if (!isCurrentPage()) return
      toast.success(res.message)
      setOpen(false)
      await load()
    } catch (e) {
      if (isCurrentPage() && e instanceof Error) toast.error(e.message)
    }
  }

  const columns: ColumnsType<HolidayItem> = [
    { title: '日期', dataIndex: 'holiday_date', width: 130 },
    {
      title: '性质', dataIndex: 'kind', width: 130,
      render: (v: string) =>
        v === 'holiday'
          ? <Tag color="green">法定节假日</Tag>
          : <Tag color="orange">调休补班日</Tag>,
    },
    { title: '名称', dataIndex: 'name' },
  ]

  if (loading && rows.length === 0) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        <DatePicker.YearPicker value={dayjs().year(year)} onChange={(v) => v && setYear(v.year())} allowClear={false} />
        {canWrite && <Button type="primary" icon={<PlusOutlined />} onClick={() => { if (!canWrite) return; form.resetFields(); setOpen(true) }}>
          录入节假日/调休
        </Button>}
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
      </Space>
      <Alert
        type="info" showIcon style={{ marginBottom: 12 }}
        message="节假日出勤按当天适用的加班规则计时和补偿。调休补班日按工作日处理。修改后请重新计算考勤。"
      />
      <Table
        size="small" rowKey="id" columns={columns} dataSource={rows}
        pagination={{ pageSize: 30, showTotal: (t) => `共 ${t} 条` }}
      />
      <Modal
        title="录入节假日/调休（支持区间批量）"
        open={open && canWrite}
        onOk={() => void submit()}
        onCancel={() => setOpen(false)}
        okText="保存"
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="kind" label="性质" rules={[{ required: true }]} initialValue="holiday">
            <Select
              options={[
                { value: 'holiday', label: '法定节假日' },
                { value: 'workday', label: '调休补班日（上班）' },
              ]}
            />
          </Form.Item>
          <Form.Item name="range" label="日期区间" rules={[{ required: true, message: '请选择区间' }]}>
            <DatePicker.RangePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="name" label="名称">
            <Input placeholder="如：国庆节 / 中秋调休补班" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

/* ---------------- Tab 3：请假记录 ---------------- */

function clockMinutes(time: string) {
  const [hour, minute] = time.split(':').map(Number)
  return hour * 60 + minute
}

function leaveBoundary(day: string, minute?: number | null) {
  if (minute == null || !Number.isInteger(minute) || minute < 0 || minute > 1440) return day
  const hours = String(Math.floor(minute / 60)).padStart(2, '0')
  return day + ' ' + hours + ':' + String(minute % 60).padStart(2, '0')
}

function LeaveTab({ onChanged, canWrite, canReadProof }: { onChanged: () => void; canWrite: boolean; canReadProof: boolean }) {
  const isCurrentPage = useCurrentPage()
  const [rows, setRows] = useState<LeaveItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const canChangeStatus = canWrite && !loading && error == null
  const actionableRows = useRef<LeaveItem[]>([])
  actionableRows.current = canChangeStatus ? rows : []
  const [open, setOpen] = useState(false)
  const [employees, setEmployees] = useState<EmployeeLite[]>([])
  const [employeesReady, setEmployeesReady] = useState(false)
  const [employeeError, setEmployeeError] = useState<unknown>(null)
  const employeeSequence = useRef(0)
  const [form] = Form.useForm()
  const employeeId = Number(Form.useWatch('employee_id', form))
  const selectedType = Form.useWatch('leave_type', form) as string | undefined
  const [types, setTypes] = useState<{ employeeId: number; items: { key: string; name: string; require_proof?: boolean }[] }>()
  const [typeError, setTypeError] = useState(false)
  const [retry, setRetry] = useState(0)
  const currentTypes = employeeId === types?.employeeId ? types : undefined
  useEffect(() => {
    let current = true
    setTypes(undefined)
    setTypeError(false)
    if (open && canWrite && employeesReady && employeeId) {
      scheduleApi.leaveOptions(employeeId).then(result => {
        if (!Array.isArray(result.items)) throw new Error()
        if (current) setTypes({ employeeId, items: result.items })
      }).catch(() => { if (current) setTypeError(true) })
    }
    return () => { current = false }
  }, [open, canWrite, employeesReady, employeeId, retry])
  const chosenType = currentTypes?.items.find(option => option.key === selectedType)
  const canSave = canWrite && employeesReady && !!chosenType && (!chosenType.require_proof || canReadProof)
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await scheduleApi.leaves({ page, page_size: 20 })
      setRows(data.items)
      setTotal(data.total)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [page])

  useEffect(() => { void load() }, [load])

  useEffect(() => () => { employeeSequence.current++ }, [])
  useEffect(() => {
    if (!canWrite) {
      employeeSequence.current++
      setOpen(false); setEmployees([]); setEmployeesReady(false); setEmployeeError(null)
      form.resetFields()
    }
  }, [canWrite, form])

  const loadEmployees = async () => {
    if (!isCurrentPage() || !canWrite) return
    const sequence = ++employeeSequence.current
    setEmployeesReady(false); setEmployeeError(null); setEmployees([])
    form.setFieldsValue({ employee_id: undefined, leave_type: undefined })
    try {
      const emp = await scheduleApi.employees()
      if (sequence !== employeeSequence.current) return
      setEmployees(emp.items)
      setEmployeesReady(true)
    } catch (e) { if (sequence === employeeSequence.current) setEmployeeError(e) }
  }
  const openCreate = () => {
    if (!isCurrentPage() || !canWrite) return
    form.resetFields()
    setOpen(true)
    void loadEmployees()
  }

  const submit = async () => {
    if (!canSave || !currentTypes) return
    try {
      const v = await form.validateFields()
      if (!isCurrentPage() || Number(v.employee_id) !== currentTypes.employeeId ||
          !currentTypes.items.some(option => option.key === v.leave_type)) return
      const range: [Dayjs, Dayjs] = v.range
      const res = await scheduleApi.createLeave({
        employee_id: currentTypes.employeeId,
        leave_type: v.leave_type,
        start_date: range[0].format('YYYY-MM-DD'),
        end_date: range[1].format('YYYY-MM-DD'),
        start_minute: clockMinutes(v.start_time),
        end_minute: clockMinutes(v.end_time),
        calculate_from_times: true,
        ...(chosenType?.require_proof && v.proof_id ? { proof_id: String(v.proof_id) } : {}),
        reason: v.reason || undefined,
      })
      if (!isCurrentPage()) return
      toast.success(res.message)
      setOpen(false)
      onChanged()
      await load()
    } catch (e) {
      if (isCurrentPage() && e instanceof Error) toast.error(e.message)
    }
  }

  const setStatus = async (id: number, status: 'approved' | 'rejected' | 'cancelled') => {
    if (!isCurrentPage() || !actionableRows.current.some(row => row.id === id && row.allowed_actions?.includes(status))) return
    try {
      const res = await scheduleApi.setLeaveStatus(id, status)
      if (!isCurrentPage()) return
      toast.success(res.message)
      onChanged()
      await load()
    } catch (e) {
      if (isCurrentPage()) toast.error(e instanceof Error ? e.message : '操作失败')
    }
  }

  const columns: ColumnsType<LeaveItem> = [
    { title: '员工', dataIndex: 'employee_name', width: 100 },
    { title: '假别', dataIndex: 'leave_type_label', width: 90 },
    {
      title: '请假起止时间', key: 'range', width: 245,
      render: (_, r) => `${leaveBoundary(r.start_date, r.start_minute)} 至 ${leaveBoundary(r.end_date, r.end_minute)}`,
    },
    { title: '天数', dataIndex: 'leave_days', width: 70 },
    ...(canReadProof ? [{ title: '请假证明', key: 'proof', render: (_: unknown, row: LeaveItem) => row.proof
      ? <LeaveProofDownload key={row.proof.id} proof={row.proof} /> : '—' }] : []),
    { title: '原因', dataIndex: 'reason', ellipsis: true },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (v: string) => {
        const m = LEAVE_STATUS_META[v] ?? { text: v, color: 'default' }
        return <Tag color={m.color}>{m.text}</Tag>
      },
    },
    {
      title: '操作', key: 'act', width: 150,
      render: (_, r) => (
        <Space size={0}>
          {r.requires_new_request && (
            <Text type="secondary">{r.status === 'cancelled' ? '已撤销，请重新申请' : '请重新申请'}</Text>
          )}
          {canChangeStatus && r.allowed_actions?.includes('approved') && (
            <Button size="small" type="link" onClick={() => void setStatus(r.id, 'approved')}>批准</Button>
          )}
          {canChangeStatus && r.allowed_actions?.includes('rejected') && (
            <Button size="small" type="link" danger onClick={() => void setStatus(r.id, 'rejected')}>驳回</Button>
          )}
          {canChangeStatus && r.allowed_actions?.includes('cancelled') && (
            <Button size="small" type="link" onClick={() => void setStatus(r.id, 'cancelled')}>撤销</Button>
          )}
        </Space>
      ),
    },
  ]

  if (loading && rows.length === 0) return <LoadingSkeleton />
  if (error) return <ErrorState error={error} onRetry={load} />

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        {canWrite && <Button type="primary" icon={<PlusOutlined />} onClick={() => void openCreate()}>
          代录请假
        </Button>}
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
      </Space>
      <Alert
        type="info" showIcon style={{ marginBottom: 12 }}
        message="已批准请假按连续起止时间与排班工作段计算分钟数，休息时间不计入。录入后请重算考勤。"
      />
      <Table
        size="small" rowKey="id" columns={columns} dataSource={rows}
        pagination={{
          current: page, pageSize: 20, total,
          showTotal: (t) => `共 ${t} 条`,
          onChange: (p) => setPage(p),
        }}
      />
      <Modal
        title="代录请假"
        open={open && canWrite}
        onOk={() => void submit()}
        onCancel={() => { employeeSequence.current++; setOpen(false) }}
        okButtonProps={{ disabled: !canSave }}
        okText="保存"
        destroyOnClose
      >
        {!employeesReady && (employeeError ? <ErrorState error={employeeError} onRetry={() => void loadEmployees()} /> : <Text>正在读取完整员工名单，请稍候。</Text>)}
        <Form form={form} layout="vertical">
          <Form.Item name="employee_id" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
            <Select
              showSearch optionFilterProp="label"
              disabled={!employeesReady}
              onChange={() => form.setFieldValue('leave_type', undefined)}
              options={employees.map((e) => ({ value: e.id, label: `${e.employee_no} ${e.name}` }))}
            />
          </Form.Item>
          <Form.Item name="leave_type" label="假别" rules={[{ required: true, message: '请选择假别' }]}>
            <Select showSearch optionFilterProp="label" disabled={!currentTypes?.items.length}
              placeholder={employeeId ? '选择该员工可代录的假别' : '请先选择员工'}
              options={currentTypes?.items.map(option => ({ value: option.key, label: option.name }))} />
          </Form.Item>
          {employeeId > 0 && typeError && <Alert type="warning" showIcon message="未能读取该员工可代录的假别。"
            action={<Button onClick={() => setRetry(n => n+1)}>重新读取假别</Button>} />}
          {currentTypes && !currentTypes.items.length && <Text>该员工当前没有可代录的假别，请核对假期设置。</Text>}
          {chosenType?.require_proof && (canReadProof
            ? <LeaveProofField key={employeeId + '-' + chosenType.key} employeeId={employeeId} />
            : <Alert type="info" message="这个假别需要证明，请由有请假证明权限的人事代录，或由员工本人申请。" />)}
          <Form.Item name="range" label="请假日期" rules={[{ required: true, message: '请选择区间' }]}>
            <DatePicker.RangePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="start_time" label="开始时间" initialValue="00:00"
            rules={[{ required: true, message: '请填写开始时间' }, { pattern: /^(?:[01]\d|2[0-3]):[0-5]\d$/, message: '时间请按09:00这样的格式填写' }]}>
            <Input placeholder="例如 09:00" maxLength={5} />
          </Form.Item>
          <Form.Item name="end_time" label="结束时间" initialValue="24:00" dependencies={['range','start_time']}
            extra="请按实际起止时间填写。当天结束可填24:00，跨过午夜请将结束日期选到次日。"
            rules={[{ required: true, message: '请填写结束时间' },
              { pattern: /^(?:(?:[01]\d|2[0-3]):[0-5]\d|24:00)$/, message: '请填写有效结束时间，当天结束可填24:00' },
              ({getFieldValue}) => ({validator(_, value) {
                const range = getFieldValue('range') as [Dayjs,Dayjs] | undefined
                const start = getFieldValue('start_time')
                if (range?.[0]?.isSame(range[1], 'day') && start && value && clockMinutes(value) <= clockMinutes(start))
                  return Promise.reject(new Error('同一天请假的结束时间要晚于开始时间。'))
                return Promise.resolve()
              }})]}>
            <Input placeholder="例如 17:30" maxLength={5} />
          </Form.Item>
          <p>保存时会按假别和实际请假时段计算时长。整天请假可保留 00:00 至 24:00。</p>
          <Form.Item name="reason" label="事由">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

/* ---------------- 页面 ---------------- */

/* ---------------- Tab 4：假期类型（W11 用户反馈⑨） ---------------- */

function LeaveTypeTab({ onChanged, canWrite }: { onChanged: () => void; canWrite: boolean }) {
  const isCurrentPage = useCurrentPage()
  const [rows, setRows] = useState<LeaveTypeConfig[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<LeaveTypeConfig | null>(null)
  const [form] = Form.useForm()
  const balanceUnit = Form.useWatch('balance_unit', form)
  const overdraft = Form.useWatch('allow_overdraft', form)
  const special = Form.useWatch('special_kind', form)
  const expiry = Form.useWatch('comp_expiry_mode', form)
  const { message: toast } = App.useApp()

  const canManage = canWrite && !loading && error == null
  const writable = useRef(canManage)
  writable.current = canManage
  const deleteConfirm = useRef<ReturnType<typeof Modal.confirm> | null>(null)
  useEffect(() => {
    if (!canManage) { setModalOpen(false); setEditing(null); form.resetFields(); deleteConfirm.current?.destroy() }
  }, [canManage, form])
  useEffect(() => () => { deleteConfirm.current?.destroy() }, [])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await schedulingApi.listLeaveTypes())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const openCreate = () => {
    if (!writable.current) return
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({ balance_unit: 'day', balance_step: null, allow_overdraft: false, overdraft_limit: 0, unit: 'day', quota_mode: 'none', allow_half_day: true, paid: false,
      gender_limit: 'none', min_unit: 'day', max_continuous_days: 0, advance_notice_days: 0, require_proof: false,
      quota_calc_mode: 'none', special_kind: 'normal', ot_to_leave_ratio: 1, expiry_months: 0,
      is_public_rest: false, tenure_rules: [] })
    setModalOpen(true)
  }

  const openEdit = (r: LeaveTypeConfig) => {
    if (!writable.current) return
    setEditing(r)
    form.setFieldsValue({
      balance_unit: r.balance_unit ?? (r.special_kind === 'compensatory' || r.unit === 'hour' ? 'hour' : 'day'),
      balance_step: r.balance_step == null ? (r.special_kind === 'compensatory' ? 0.5 : null) : Number(r.balance_step),
      allow_overdraft: r.allow_overdraft === true, overdraft_limit: Number(r.overdraft_limit ?? 0),
      key: r.key, name: r.name, paid: r.paid, unit: r.unit,
      annual_quota: r.annual_quota != null ? Number(r.annual_quota) : undefined,
      quota_mode: r.quota_mode, allow_half_day: r.allow_half_day, remark: r.remark,
      gender_limit: r.gender_limit ?? 'none', min_unit: r.min_unit ?? 'day',
      max_continuous_days: r.max_continuous_days ?? 0,
      advance_notice_days: r.advance_notice_days ?? 0, require_proof: r.require_proof ?? false,
      quota_calc_mode: r.quota_calc_mode ?? 'none',
      annual_tenure_rules: r.annual_tenure_rules ?? null,
      special_kind: r.special_kind ?? 'normal',
      comp_expiry_mode:(!r.comp_expiry_mode || r.comp_expiry_mode === 'rolling_months') && !r.expiry_months ? 'none' : r.comp_expiry_mode ?? 'rolling_months',
      comp_expiry_month:r.comp_expiry_month ?? undefined, comp_expiry_anchor_year:r.comp_expiry_anchor_year ?? undefined,
      ot_type_scope: r.ot_type_scope ?? 'all',
      ot_to_leave_ratio: r.ot_to_leave_ratio ?? 1,
      expiry_months: r.expiry_months ?? 0,
      is_public_rest: r.is_public_rest ?? false,
    })
    setModalOpen(true)
  }

  const submit = async () => {
    if (!writable.current) return
    try {
      const v = await form.validateFields()
      if (!isCurrentPage()) return
      if (!writable.current) return
      setBusy(true)
      const body = {
        key: String(v.key),
        name: String(v.name),
        balance_unit: v.balance_unit as 'hour' | 'day', balance_step: v.balance_step == null ? null : Number(v.balance_step),
        allow_overdraft: v.allow_overdraft === true, overdraft_limit: v.allow_overdraft === true ? Number(v.overdraft_limit) : 0,
        paid: !!v.paid,
        unit: String(v.unit ?? 'day'),
        annual_quota: v.annual_quota != null ? Number(v.annual_quota) : null,
        quota_mode: String(v.quota_mode ?? 'none'),
        allow_half_day: !!v.allow_half_day,
        gender_limit: String(v.gender_limit ?? 'none'),
        min_unit: String(v.min_unit ?? 'day'),
        max_continuous_days: Number(v.max_continuous_days ?? 0),
        advance_notice_days: Number(v.advance_notice_days ?? 0),
        require_proof: !!v.require_proof,
        quota_calc_mode: String(v.quota_calc_mode ?? 'none'),
        annual_tenure_rules: Array.isArray(v.annual_tenure_rules)
          ? (v.annual_tenure_rules as { years?: number; days?: number }[])
              .filter((r) => r && r.years != null && r.days != null)
              .map((r) => ({ years: Number(r.years), days: Number(r.days) }))
          : null,
        special_kind: String(v.special_kind ?? 'normal'),
        ot_type_scope: v.special_kind === 'compensatory' ? String(v.ot_type_scope ?? 'all') : null,
        ot_to_leave_ratio: Number(v.ot_to_leave_ratio ?? 1),
        expiry_months: v.special_kind === 'compensatory' && v.comp_expiry_mode === 'year_end' ? 12 : v.special_kind === 'compensatory' && v.comp_expiry_mode === 'none' ? 0 : Number(v.expiry_months ?? 0),
        ...(v.special_kind === 'compensatory' ? {
          comp_expiry_mode:v.comp_expiry_mode === 'none' ? 'rolling_months' : v.comp_expiry_mode,
          comp_expiry_month:['designated_month','period_end'].includes(v.comp_expiry_mode) ? v.comp_expiry_month : null,
          comp_expiry_anchor_year:['period_end','designated_month'].includes(v.comp_expiry_mode) ? v.comp_expiry_anchor_year : null,
        } : {}),
        is_public_rest: !!v.is_public_rest,
        remark: v.remark ? String(v.remark) : undefined,
      }
      const res = editing
        ? await schedulingApi.updateLeaveType(editing.id, body)
        : await schedulingApi.createLeaveType(body)
      if (!isCurrentPage()) return
      toast.success(res.message)
      setModalOpen(false)
      setEditing(null)
      await load()
      if (isCurrentPage()) onChanged()
    } catch (e) {
      if (isCurrentPage() && e instanceof Error) toast.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const remove = (r: LeaveTypeConfig) => {
    if (!isCurrentPage() || !writable.current) return
    deleteConfirm.current = Modal.confirm({
      title: `删除假期类型「${r.name}」？`,
      content: '已有请假记录引用时将停用而非删除。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        if (!isCurrentPage() || !writable.current) return
        try {
          const res = await schedulingApi.deleteLeaveType(r.id)
          if (!isCurrentPage()) return
          toast.success(res.message)
          await load()
          if (isCurrentPage()) onChanged()
        } catch (e) {
          if (isCurrentPage()) toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const columns: ColumnsType<LeaveTypeConfig> = [
    { title: '编码', dataIndex: 'key', width: 110 },
    { title: '名称', dataIndex: 'name', width: 110 },
    { title: '计薪', dataIndex: 'paid', width: 70,
      render: (v: boolean) => (v ? <Tag color="green">计薪</Tag> : <Tag>不计薪</Tag>) },
    { title: '单位', dataIndex: 'unit', width: 70,
      render: (v: string) => (v === 'hour' ? '小时' : '天') },
    { title: '年度额度', dataIndex: 'annual_quota', width: 100,
      render: (v: string | null, r) => {
        if (r.quota_calc_mode === 'tenure') return <Tag color="geekblue">按司龄计算</Tag>
        return (v != null ? `${v} 天` : '不限')
      } },
    { title: '余额规则', key: 'balance', render: (_, r) => {
      const unit = (r.balance_unit ?? (r.special_kind === 'compensatory' ? 'hour' : r.unit)) === 'hour' ? '小时' : '天'
      const step = r.balance_step == null ? '' : `，每次按 ${Number(r.balance_step)} ${unit}计算`
      return `${unit}${step}，${r.allow_overdraft ? '最多可透支 ' + r.overdraft_limit + ' ' + unit : '不允许透支'}`
    } },
    { title: '额度模式', dataIndex: 'quota_mode', width: 110,
      render: (v: string) => ({ none: '不限额', annual: '按年发放', onboard: '入职发放' }[v] ?? v) },
    { title: '类别', key: 'kind', width: 90,
      render: (_, r) => {
        if (r.special_kind === 'compensatory') return <Tag color="orange">调休</Tag>
        if (r.is_public_rest) return <Tag color="cyan">公休</Tag>
        return <Tag>普通</Tag>
      } },
    { title: '半天假', dataIndex: 'allow_half_day', width: 80,
      render: (v: boolean) => (v ? '允许' : '不允许') },
    { title: '状态', dataIndex: 'status', width: 80,
      render: (v: string) => (v === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    {
      title: '操作', key: 'actions', width: 130,
      render: (_, r) => canManage ? (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => openEdit(r)}>编辑</Button>
          <Button size="small" type="link" danger onClick={() => remove(r)}>删除</Button>
        </Space>
      ) : null,
    },
  ]

  return (
    <div>
      <Space style={{ marginBottom: 12 }}>
        {canManage && <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>新增假期类型</Button>}
        <Button icon={<ReloadOutlined />} onClick={() => void load()} />
      </Space>
      {error != null && <ErrorState error={error} onRetry={() => void load()} />}
      {error == null && (
        <Table
          rowKey="id" size="small" columns={columns}
          dataSource={rows.filter((r) => r.status === 'active' || editing?.id === r.id)}
          loading={loading}
          pagination={false}
          locale={{ emptyText: '暂无假期类型' }}
        />
      )}
      <Modal
        title={editing ? `修改假期类型：${editing.name}` : '新增假期类型'}
        open={modalOpen && canManage}
        onOk={() => void submit()}
        onCancel={() => { setModalOpen(false); setEditing(null) }}
        confirmLoading={busy}
        okText="保存"
      >
        <Form form={form} layout="vertical" onValuesChange={changed => {
          if (changed.special_kind === 'compensatory' && editing?.special_kind !== 'compensatory') {
            form.setFieldsValue({ balance_unit:'hour', balance_step:0.5, comp_expiry_mode:'none', expiry_months:0 })
          }
          if (changed.comp_expiry_mode === 'designated_month') {
            form.setFieldsValue({expiry_months:12,comp_expiry_anchor_year:form.getFieldValue('comp_expiry_anchor_year') ?? dayjs().year()})
          }
          if (changed.comp_expiry_mode === 'period_end') {
            form.setFieldsValue({expiry_months:form.getFieldValue('expiry_months') || 1,comp_expiry_anchor_year:form.getFieldValue('comp_expiry_anchor_year') ?? dayjs().year()})
          }
          if (changed.balance_unit && form.getFieldValue('special_kind') === 'compensatory') {
            const step = form.getFieldValue('balance_step')
            if (changed.balance_unit === 'day' && step === 0.5) form.setFieldValue('balance_step', 0.0625)
            if (changed.balance_unit === 'hour' && step === 0.0625) form.setFieldValue('balance_step', 0.5)
          }
          if (changed.allow_overdraft === false) form.setFieldValue('overdraft_limit', 0)
        }}>
          <Space size={12}>
            <Form.Item name="key" label="编码" rules={[{ required: true, pattern: /^[a-z][a-z0-9_]*$/, message: '小写字母开头' }]}
              extra={editing ? '编码不可修改' : undefined}>
              <Input placeholder="e.g. visit_family" disabled={!!editing} style={{ width: 150 }} />
            </Form.Item>
            <Form.Item name="name" label="名称" rules={[{ required: true, message: '必填' }]}>
              <Input placeholder="探亲假" style={{ width: 130 }} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="paid" label="是否计薪" initialValue={false}>
              <Select style={{ width: 110 }} options={[
                { value: true, label: '计薪' }, { value: false, label: '不计薪' },
              ]} />
            </Form.Item>
            <Form.Item name="unit" label="单位" initialValue="day">
              <Select style={{ width: 90 }} options={[
                { value: 'day', label: '天' }, { value: 'hour', label: '小时' },
              ]} />
            </Form.Item>
            <Form.Item name="annual_quota" label="年度额度" extra="留空不限">
              <InputNumber min={0} max={366} style={{ width: 100 }} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="quota_mode" label="额度模式" initialValue="none">
              <Select style={{ width: 130 }} options={[
                { value: 'none', label: '不限额' },
                { value: 'annual', label: '按自然年发放' },
                { value: 'onboard', label: '入职时发放' },
              ]} />
            </Form.Item>
            <Form.Item name="allow_half_day" label="半天假" initialValue={true}>
              <Select style={{ width: 110 }} options={[
                { value: true, label: '允许' }, { value: false, label: '不允许' },
              ]} />
            </Form.Item>
          </Space>
          {/* W13 反馈③④⑤⑥：额度计算方式 / 调休 / 公休 */}
          <Space size={12}>
            <Form.Item name="quota_calc_mode" label="额度计算方式" initialValue="none"
              extra="按司龄=按入职年数分档自动计算">
              <Select style={{ width: 140 }} options={[
                { value: 'none', label: '无固定额度' },
                { value: 'fixed', label: '固定额度' },
                { value: 'tenure', label: '按司龄计算' },
              ]} />
            </Form.Item>
            <Form.Item name="special_kind" label="假期类别" initialValue="normal"
              extra="同一时间只可使用一个调休假别，额度按有效加班核对后转入。">
              <Select style={{ width: 120 }} options={[
                { value: 'normal', label: '普通假期' },
                { value: 'compensatory', label: '调休（关联加班）' },
              ]} />
            </Form.Item>
          </Space>
          <Space wrap align="start">
            <Form.Item name="balance_unit" label="余额单位" rules={[{required:true,message:'请选择余额单位'}]}>
              <Select style={{width:115}} options={[{value:'hour',label:'小时'},{value:'day',label:'天'}]}/>
            </Form.Item>
            <Form.Item name="balance_step" label="最小计算步长" extra={special === 'compensatory' ? '按天显示时 1 天为 8 小时。调休步长至少为 0.5 小时。' : '原来未设步长的普通假别可以留空。'}
              rules={[{required:special === 'compensatory',message:'请填写调休的计算步长'}, {validator:(_, v) => v == null || (Number(v) > 0 && (special !== 'compensatory' || Number(v) * (balanceUnit === 'day' ? 8 : 1) >= 0.5)) ? Promise.resolve() : Promise.reject(new Error(special === 'compensatory' ? '调休步长至少为0.5小时（0.0625天）' : '计算步长须大于零'))}]}>
              <InputNumber addonAfter={balanceUnit === 'hour' ? '小时' : '天'} style={{width:125}} min={0} />
            </Form.Item>
            <Form.Item name="allow_overdraft" label="余额不足时">
              <Select style={{width:130}} options={[{value:false,label:'不允许透支'},{value:true,label:'允许透支'}]}/>
            </Form.Item>
            {overdraft && <Form.Item name="overdraft_limit" label="最多可透支" rules={[{required:true,message:'请填写透支上限'},
              {validator:(_,v) => Number(v) > 0 ? Promise.resolve() : Promise.reject(new Error('透支上限须大于零'))}]}>
              <InputNumber addonAfter={balanceUnit === 'hour' ? '小时' : '天'} min={0} style={{width:125}} />
            </Form.Item>}
          </Space>
          <Form.Item noStyle shouldUpdate={(p, c) =>
            p.quota_calc_mode !== c.quota_calc_mode || p.special_kind !== c.special_kind}>
            {({ getFieldValue }) => (
              <>
                {getFieldValue('quota_calc_mode') === 'tenure' && (
                  <Form.List name="annual_tenure_rules" initialValue={[]}>
                    {(fields, { add, remove }) => (
                      <div style={{ border: '1px dashed #d9d9d9', borderRadius: 6, padding: 8, marginBottom: 8 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          司龄分档（满 N 年享受 M 天，取满足条件的最高档）
                        </Text>
                        {fields.map((field) => (
                          <Space key={field.key} size={8} style={{ display: 'flex', marginBottom: 4 }}>
                            <Form.Item name={[field.name, 'years']} noStyle>
                              <InputNumber min={0} max={40} placeholder="满(年)" addonAfter="年" style={{ width: 120 }} />
                            </Form.Item>
                            <Form.Item name={[field.name, 'days']} noStyle>
                              <InputNumber min={0} max={366} placeholder="额度(天)" addonAfter="天" style={{ width: 130 }} />
                            </Form.Item>
                            <Button size="small" type="text" danger onClick={() => remove(field.name)}>删</Button>
                          </Space>
                        ))}
                        <Button size="small" type="dashed" onClick={() => add({ years: fields.length + 1, days: 5 })}>
                          + 加一档
                        </Button>
                      </div>
                    )}
                  </Form.List>
                )}
                {getFieldValue('special_kind') === 'compensatory' && (
                  <Space size={12}>
                    <Form.Item name="ot_type_scope" label="可抵扣加班类型" initialValue="all">
                      <Select style={{ width: 140 }} options={[
                        { value: 'all', label: '全部加班' },
                        { value: 'workday', label: '仅工作日加班' },
                        { value: 'restday', label: '仅休息日加班' },
                        { value: 'holiday', label: '仅法定节假日加班' },
                      ]} />
                    </Form.Item>
                    <Form.Item name="ot_to_leave_ratio" label="原假别中的加班换休比例" initialValue={1}
                      extra="新转入额度使用加班发生日对应的已启用加班规则中的比例。">
                      <InputNumber min={0.1} max={10} step={0.1} style={{ width: 120 }} />
                    </Form.Item>
                  </Space>
                )}
                <Space size={12}>
                  {special === 'compensatory' ? <Space direction="vertical">
                    {editing && Number(editing.expiry_months) > 24 && <Alert type="warning" message={`原调休有效期为 ${editing.expiry_months} 个月。请核对原记录，新设置最长为 24 个月。`} />}
                    <Form.Item name="comp_expiry_mode" label="未用调休何时清零" rules={[{required:true,message:'请选择清零方式'}]}>
                      <Select style={{width:225}} options={[
                        {value:'none',label:'不清零（长期有效）'}, {value:'rolling_months',label:'每笔转入后按月到期'}, {value:'period_end',label:'每隔指定月数，在月底清零'},
                        {value:'year_end',label:'每年年底清零'}, {value:'designated_month',label:'每年或每两年在指定月月底清零'},
                      ]}/>
                    </Form.Item>
                    {expiry === 'rolling_months' && <Form.Item name="expiry_months" label="转入后有效月数"
                      extra="每笔分别计算，最长24个月。"
                      rules={[{required:true,message:'请填写有效月数'},{type:'integer',min:1,max:24,message:'请核对有效月数，最长24个月'}]}>
                      <InputNumber min={1} max={24}/>
                    </Form.Item>}
                    {expiry === 'period_end' && <Form.Item name="expiry_months" label="每隔几个月清零" rules={[{required:true,type:'integer',min:1,max:24,message:'请输入1至24之间的整月数'}]}>
                      <InputNumber min={1} max={24}/>
                    </Form.Item>}
                    {expiry === 'designated_month' && <>
                      <Form.Item name="expiry_months" label="清零频率" rules={[{required:true}]}><Select options={[{value:12,label:'每年'},{value:24,label:'每两年'}]}/></Form.Item>
                    </>}
                    {['period_end','designated_month'].includes(expiry) && <>
                      <p>请选择一次清零的年月。该月最后一天仍可使用余额，其他清零日按所选周期向前、向后推算。</p>
                      <Form.Item name="comp_expiry_anchor_year" label="一次清零的年份" rules={[{required:true,message:'请填写清零年份'}]}><InputNumber precision={0}/></Form.Item>
                      <Form.Item name="comp_expiry_month" label="一次清零的月份" rules={[{required:true,message:'请选择清零月份'}]}>
                        <Select options={Array.from({length:12},(_,i)=>({value:i+1,label:(i+1)+'月'}))}/>
                      </Form.Item>
                    </>}
                  </Space> : <Form.Item name="expiry_months" label="额度有效期（月）" initialValue={0} extra="填0表示长期有效。">
                    <InputNumber min={0} max={120} style={{width:140}}/>
                  </Form.Item>}
                  <Form.Item name="is_public_rest" label="是否公休" initialValue={false}
                    extra="公休随排班休息日，不计薪不扣薪">
                    <Select style={{ width: 100 }} options={[
                      { value: false, label: '否' }, { value: true, label: '是' },
                    ]} />
                  </Form.Item>
                </Space>
              </>
            )}
          </Form.Item>
          {/* W12 用户反馈⑪：假期规则（性别限制/最小单位/单次上限/提前天数/证明材料） */}
          <Space size={12}>
            <Form.Item name="gender_limit" label="性别限制" initialValue="none">
              <Select style={{ width: 110 }} options={[
                { value: 'none', label: '不限' },
                { value: 'female', label: '限女性' },
                { value: 'male', label: '限男性' },
              ]} />
            </Form.Item>
            <Form.Item name="min_unit" label="最小请假单位" initialValue="day">
              <Select style={{ width: 110 }} options={[
                { value: 'day', label: '整天' },
                { value: 'half', label: '半天' },
                { value: 'hour', label: '小时' },
              ]} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="max_continuous_days" label="单次连续上限(天)" initialValue={0}
              extra="0 = 不限">
              <InputNumber min={0} max={366} style={{ width: 130 }} />
            </Form.Item>
            <Form.Item name="advance_notice_days" label="需提前申请(天)" initialValue={0}
              extra="0 = 不限制">
              <InputNumber min={0} max={90} style={{ width: 130 }} />
            </Form.Item>
            <Form.Item name="require_proof" label="证明材料" initialValue={false}>
              <Select style={{ width: 100 }} options={[
                { value: false, label: '不需要' }, { value: true, label: '需要' },
              ]} />
            </Form.Item>
          </Space>
          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}

export default function SchedulePage({ user }: { user?: CurrentUser | null }) {
  const canReadAttendance = canAccess(user, 'attendance:read')
  const canReadLeave = canAccess(user, 'leave:read')
  const canManageAttendance = canAccess(user, 'attendance:write')
  const canRecalculate = canAccess(user, 'attendance:calculate')
  const [reloadKey, setReloadKey] = useState(0)
  const bump = () => setReloadKey((k) => k + 1)
  const items = [
    ...(canReadAttendance ? [
      { key: 'schedule', label: '排班计划', children: <ScheduleTab onChanged={bump} canWrite={canManageAttendance}
        canRecalculate={canRecalculate} canExport={canAccess(user, 'attendance:schedule_export')} /> },
      { key: 'holidays', label: '节假日调休', children: <HolidayTab canWrite={canManageAttendance} /> },
    ] : []),
    ...(canReadLeave ? [
      { key: 'leaves', label: '请假记录', children: <LeaveTab onChanged={bump} canWrite={canAccess(user, 'leave:write')}
        canReadProof={canAccess(user, 'attendance:leave_proof_read')} /> },
    ] : []),
    ...(canReadAttendance ? [
      { key: 'leave-types', label: '假期类型', children: <LeaveTypeTab onChanged={bump} canWrite={canManageAttendance} /> },
    ] : []),
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader title="排班与请假" />
      <Card key={accessSignature(user) + ':' + reloadKey}>
        {items.length > 0
          ? <Tabs defaultActiveKey={items[0].key} items={items} />
          : <Alert type="info" showIcon message="当前账号没有排班或请假记录的查看权限。" />}
      </Card>
    </div>
  )
}
