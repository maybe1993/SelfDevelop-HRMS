import { Alert, Table } from 'antd'
import dayjs from 'dayjs'
import type { SalaryDayCountMode } from '../api/payroll'

const overtimeScenes = { workday: '工作日', restday: '休息日', holiday: '法定节假日' }
const compensationModes = { ot_pay: '发加班费', compensatory: '转调休' }
const dayCountLabels: Record<SalaryDayCountMode, string> = {
  fixed_21_75: '固定 21.75 天',
  calendar_days: '自然天数',
  workdays: '工作日天数',
  scheduled_days: '排班天数',
}

interface OvertimeCompensation {
  day: string
  scene: keyof typeof overtimeScenes
  effective_minutes: number
  pay_mode: keyof typeof compensationModes
  ratio: string
}

interface SalaryDayCountBasis {
  daily_work_hours?: string
  mode: SalaryDayCountMode
  days: string
  start_date: string
  end_date: string
}

interface EmploymentTerm {
  start: string
  end: string
  workdays: number
  gross_base: string
  attendance_reduction: string
  overtime_pay: string
}

export interface SalaryRateBasis {
  day_count?: SalaryDayCountBasis
  fixed_tail_day_count?: string
  segments?: { start: string; end: string; monthly: string | number; workdays: number | string }[]
  workdays?: number | string
  attendance_proration?: string
  weighted_monthly?: string | number
  overtime_compensation?: OvertimeCompensation[]
  employment_terms?: EmploymentTerm[]
}

function MonthlySalaryRateExplanation({ value }: { value: SalaryRateBasis }) {
  const byDate = value.attendance_proration === 'by_effective_date'
  const segments = value.segments ?? []
  const divisor = value.fixed_tail_day_count ?? value.day_count?.days ?? '21.75'
  const note = <p>固定月薪按出勤发放时，缺勤按当天生效的工资标准折算。入职月和离职月先算在职期间应发工资，再按缺勤当天的月薪除以 {divisor}，乘以缺勤天数扣款。缺半天按 0.5 天算。</p>
  if (byDate && Array.isArray(segments) && segments.length === 0) {
    return <section><h4>固定工资怎样核算缺勤</h4>{note}</section>
  }
  if (!Array.isArray(segments) || !segments.length || value.workdays == null || value.weighted_monthly == null) {
    return <Alert type="warning" message="本期月薪的分段资料需要薪资专员核对。" />
  }
  return <section>
    <h4>本期月薪分段计算</h4>
    <p>按各段生效的月薪和计入的工作日折算。本期共 {value.workdays} 个工作日，折算月薪为 {value.weighted_monthly} 元。</p>
    {byDate && note}
    <Table size="small" rowKey="start" dataSource={segments} pagination={false} columns={[
      { title: '开始日期', dataIndex: 'start' }, { title: '结束日期', dataIndex: 'end' },
      { title: '该段月薪（元）', dataIndex: 'monthly' }, { title: '计入工作日', dataIndex: 'workdays' },
    ]} />
  </section>
}

const validDate = (value: unknown): value is string => typeof value === 'string'
  && /^\d{4}-\d{2}-\d{2}$/.test(value) && dayjs(value).format('YYYY-MM-DD') === value
const validAmount = (value: unknown) => typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value)

function EmploymentTermExplanation({ terms }: { terms: EmploymentTerm[] }) {
  if (!Array.isArray(terms) || !terms.length || terms.some(term => !term || !validDate(term.start) || !validDate(term.end)
    || term.start > term.end || !Number.isSafeInteger(term.workdays) || term.workdays < 0 || !validAmount(term.gross_base)
    || !validAmount(term.attendance_reduction) || !validAmount(term.overtime_pay))) {
    return <Alert type="warning" message="本期分段任职的工资资料需要薪资专员核对。" />
  }
  return <section>
    <h4>本期按任职分段计算</h4>
    <p>加班费按加班当天的工资标准和倍率计算。社保、公积金和整月一次性项目只计一次。实际发放和扣款见工资项目。</p>
    <Table size="small" rowKey="termIndex" dataSource={terms.map((term, termIndex) => ({ ...term, termIndex }))} pagination={false} columns={[
      { title: '计薪开始日期', dataIndex: 'start' }, { title: '计薪结束日期', dataIndex: 'end' },
      { title: '计入工作日', dataIndex: 'workdays' }, { title: '固定月薪折算额（元）', dataIndex: 'gross_base' },
      { title: '按出勤折算的参考扣款（元）', dataIndex: 'attendance_reduction' },
      { title: '加班费折算额（元）', dataIndex: 'overtime_pay' },
    ]} />
  </section>
}

export function SalaryRateExplanation({ value, visible = true }: { value?: SalaryRateBasis | null; visible?: boolean }) {
  if (!value || !visible) return null
  const overtime = value.overtime_compensation
  const hasOvertime = Boolean(overtime?.length)
  const dayCount = value.day_count
  const showMonthly = Boolean(value.attendance_proration || value.segments?.length) || (!dayCount && !hasOvertime)
  return <>
    {dayCount && <section>
      <h4>工资折算依据</h4>
      <p>折算方式：{dayCountLabels[dayCount.mode] ?? '请核对方案'}</p>
      <p>考勤期间：{dayCount.start_date} 至 {dayCount.end_date}</p>
      <p>折算天数：{dayCount.days} 天</p>
      <p>本期按每天 {dayCount.daily_work_hours ?? '8'} 小时折算时薪。</p>
      {value.fixed_tail_day_count && <p>跨月离职的固定工资尾款按 {value.fixed_tail_day_count} 天折算。</p>}
    </section>}
    {value.employment_terms !== undefined ? <EmploymentTermExplanation terms={value.employment_terms} />
      : showMonthly && <MonthlySalaryRateExplanation value={value} />}
    {hasOvertime && <section>
      <h4>已留存倍率的加班记录</h4>
      <Table<OvertimeCompensation> size="small" pagination={false} dataSource={overtime}
        rowKey={row => `${row.day}-${row.scene}`} columns={[
          { title: '日期', dataIndex: 'day' },
          { title: '加班场景', render: (_, row) => overtimeScenes[row.scene] },
          { title: '计入分钟', dataIndex: 'effective_minutes' },
          { title: '办理方式', render: (_, row) => compensationModes[row.pay_mode] },
          { title: '加班费倍率或调休比例', render: (_, row) => `${row.ratio} 倍` },
        ]} />
    </section>}
  </>
}
