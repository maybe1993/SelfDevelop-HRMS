import { Alert, Table } from 'antd'

const overtimeScenes = { workday: '工作日', restday: '休息日', holiday: '法定节假日' }
const compensationModes = { ot_pay: '发加班费', compensatory: '转调休' }

interface OvertimeCompensation {
  day: string
  scene: keyof typeof overtimeScenes
  effective_minutes: number
  pay_mode: keyof typeof compensationModes
  ratio: string
}

export interface SalaryRateBasis {
  segments: { start: string; end: string; monthly: string | number; workdays: number | string }[]
  workdays?: number | string
  attendance_proration?: string
  weighted_monthly?: string | number
  overtime_compensation?: OvertimeCompensation[]
}

function MonthlySalaryRateExplanation({ value }: { value: SalaryRateBasis }) {
  const byDate = value.attendance_proration === 'by_effective_date'
  const note = <p>固定月薪按出勤发放时，缺勤按当天生效的工资标准折算。入职月和离职月先算在职期间应发工资，再按缺勤当天的月薪除以 21.75，乘以缺勤天数扣款。缺半天按 0.5 天算。</p>
  if (byDate && Array.isArray(value.segments) && value.segments.length === 0) {
    return <section><h4>固定工资怎样核算缺勤</h4>{note}</section>
  }
  if (!Array.isArray(value.segments) || !value.segments.length || value.workdays == null || value.weighted_monthly == null) {
    return <Alert type="warning" message="本期月薪的分段资料需要薪资专员核对。" />
  }
  return <section>
    <h4>本期月薪分段计算</h4>
    <p>按各段生效的月薪和计入的工作日折算。本期共 {value.workdays} 个工作日，折算月薪为 {value.weighted_monthly} 元。</p>
    {byDate && note}
    <Table size="small" rowKey="start" dataSource={value.segments} pagination={false} columns={[
      { title: '开始日期', dataIndex: 'start' }, { title: '结束日期', dataIndex: 'end' },
      { title: '该段月薪（元）', dataIndex: 'monthly' }, { title: '计入工作日', dataIndex: 'workdays' },
    ]} />
  </section>
}

export function SalaryRateExplanation({ value, visible = true }: { value?: SalaryRateBasis | null; visible?: boolean }) {
  if (!value || !visible) return null
  const overtime = value.overtime_compensation
  const hasOvertime = Boolean(overtime?.length)
  const showMonthly = !hasOvertime || Boolean(value.attendance_proration || value.segments?.length)
  return <>
    {showMonthly && <MonthlySalaryRateExplanation value={value} />}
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
