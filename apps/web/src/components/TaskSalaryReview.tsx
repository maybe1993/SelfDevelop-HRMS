import { SalaryAttendanceDates, type SalaryAttendancePeriod } from './SalaryAttendanceDates'
import { SalaryRateExplanation, type SalaryRateBasis } from './SalaryRateExplanation'
import { useRef, useState } from 'react'
import { Alert, Button, Modal, Space, Table } from 'antd'
import { api, ApiError } from '../api/client'
import AnnualPayExplanation, { type AnnualExplanation } from './AnnualPayExplanation'
import { ErrorState } from './States'
import { useRoleAccess } from './RoleAccess'
import { useCurrentPage } from '../utils/use-current-page'
interface Row { id: number; employee_no: string; employee_name: string; gross_pay: string; tax: string; final_net_pay: string
  attendance_period?: SalaryAttendancePeriod | null
  insurance_needs_refresh?: boolean; insurance_message?: string | null
  salary_rate_explanation?: SalaryRateBasis | null; annual_explanation?: AnnualExplanation | null; items: { name: string; amount: string; item_type: string }[] }
interface Result { task_id: number; total: number; read_token: string; items: Row[] }
const kinds: Record<string, string> = { income: '收入', deduction: '扣款', statistical: '仅统计', tax: '计税' }
export default function TaskSalaryReview({ task }: { task: { id: number; period: string; status?: string } }) {
  const access = useRoleAccess(), alive = useCurrentPage(), visible = access.canView('payroll:view_amount', 'payroll')
  const [open, setOpen] = useState(false), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [rows, setRows] = useState<Row[]>([]), [total, setTotal] = useState(0), [page, setPage] = useState(1)
  const serial = useRef(0), token = useRef('')
  async function load(next: number, fresh = false) {
    const request = ++serial.current
    if (fresh) { token.current = ''; setRows([]); setTotal(0) }
    setOpen(true); setLoading(true); setError(null)
    try {
      const r = await api.get<Result>(`/v1/payroll/tasks/${task.id}/details?page=${next}&page_size=50`)
      if (!alive() || request !== serial.current) return
      if (r.task_id !== task.id || !Number.isSafeInteger(r.total) || r.total < 0 || !Array.isArray(r.items) || !/^[0-9a-f]{64}$/.test(r.read_token)
        || r.items.length !== Math.min(50, Math.max(0, r.total - (next - 1) * 50))
        || r.items.some(i => !Number.isSafeInteger(i.id) || i.id <= 0 || !Array.isArray(i.items) || typeof i.employee_name !== 'string'
          || typeof i.employee_no !== 'string' || typeof i.gross_pay !== 'string' || typeof i.tax !== 'string' || typeof i.final_net_pay !== 'string')
        || new Set(r.items.map(i => i.id)).size !== r.items.length || (token.current && (token.current !== r.read_token || total !== r.total)))
        throw new ApiError(409, { code: 'PAYROLL_RESULT_CHANGED', message: '试算结果已有变化或未读完整，请重新打开核对。' })
      token.current = r.read_token; setRows(r.items); setTotal(r.total); setPage(next)
    } catch (e) { if (alive() && request === serial.current) { setRows([]); token.current = ''; setError(e) } }
    finally { if (alive() && request === serial.current) setLoading(false) }
  }
  function close() { serial.current++; token.current = ''; setOpen(false); setRows([]); setTotal(0); setError(null) }
  const amount = (v: string) => visible ? v : '***'
  return <>
    <Button type="link" size="small" onClick={() => void load(1, true)}>核对工资明细</Button>
    <Modal title={`${task.period}工资明细`} open={open} onCancel={close} footer={null} width={1100} destroyOnClose>
      <Alert type="info" message="以下是本次试算保留的明细。配置变化后请重新试算，锁定时会再次核对。" style={{ marginBottom: 12 }} />
      {error ? <ErrorState error={error} onRetry={() => void load(1, true)} /> : <Table rowKey="id" dataSource={rows} loading={loading}
        pagination={{ current: page, pageSize: 50, total, onChange: n => void load(n), showSizeChanger: false }}
        columns={[{ title: '工号', dataIndex: 'employee_no' }, { title: '员工', dataIndex: 'employee_name' },
          { title: '应发（元）', render: (_, r) => amount(r.gross_pay) }, { title: '个税（元）', render: (_, r) => amount(r.tax) },
          { title: '实发含调整（元）', render: (_, r) => amount(r.final_net_pay) }]}
        expandable={{ expandedRowRender: row => <Space direction="vertical" style={{ width: '100%' }}>
          {task.status === 'calculated' && row.insurance_needs_refresh && <Alert type="warning" showIcon
            message={visible && row.insurance_message ? row.insurance_message : '工资依据有变化，请由可查看金额的薪资专员核对后重新试算。'} />}
          <SalaryAttendanceDates value={row.attendance_period} />
          <SalaryRateExplanation value={row.salary_rate_explanation} visible={visible} />
          <AnnualPayExplanation value={row.annual_explanation} visible={visible} />
          <Table size="small" pagination={false} rowKey="key" dataSource={row.items.map((r, key) => ({ ...r, key }))} columns={[
            { title: '工资项目', dataIndex: 'name' }, { title: '金额（元）', render: (_, r) => amount(r.amount) },
            { title: '项目性质', render: (_, r) => kinds[r.item_type] ?? '待核对' },
          ]} />
        </Space> }} />}
    </Modal>
  </>
}
