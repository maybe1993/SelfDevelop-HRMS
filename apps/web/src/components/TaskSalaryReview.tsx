import { SalaryAttendanceDates, type SalaryAttendancePeriod } from './SalaryAttendanceDates'
import { SalaryRateExplanation, type SalaryRateBasis } from './SalaryRateExplanation'
import { useMemo, useRef, useState } from 'react'
import { Alert, Button, Modal, Space } from 'antd'
import { payrollApi } from '../api/payroll'
import { PAYROLL_REOPEN } from '../api/payroll-reopen'
import { api, ApiError } from '../api/client'
import AnnualPayExplanation, { type AnnualExplanation } from './AnnualPayExplanation'
import { ErrorState } from './States'
import { useRoleAccess } from './RoleAccess'
import { useCurrentPage } from '../utils/use-current-page'
import { PayrollAdjustmentDialog } from './PayrollAdjustmentDialog'
import { PayrollReopenReview } from './PayrollReopenReview'
import { VirtualizedTable } from './VirtualizedTable'
import { SickLeavePayrollReview, sickLeaveStatus } from './SickLeavePayrollReview'
import { SICK_LEAVE_ASSESS } from './SickLeavePaySettings'
import type { SickLeaveDraft } from '../api/sick-leave-pay'
interface Row { id: number; employee_no: string; employee_name: string; gross_pay: string; tax: string; final_net_pay: string
  employee_id?: number
  period?: string
  payslip_issued?: boolean
  status?: string
  sick_leave?: SickLeaveDraft | null
  attendance_period?: SalaryAttendancePeriod | null
  insurance_needs_refresh?: boolean; insurance_message?: string | null
  salary_rate_explanation?: SalaryRateBasis | null; annual_explanation?: AnnualExplanation | null; items: { name: string; amount: string; item_type: string }[] }
interface Result { task_id: number; total: number; read_token: string; items: Row[] }
const kinds: Record<string, string> = { income: '收入', deduction: '扣款', statistical: '仅统计', tax: '计税' }

function SalaryItems({ row, visible }: { row: Row; visible: boolean }) {
  const items = useMemo(() => row.items.map((item, key) => ({ ...item, key })), [row.items])
  return <VirtualizedTable size="small" pagination={false} rowKey="key" dataSource={items}
    scrollLabel={`${row.employee_name}工资项目滚动区`} viewport={{ x: 620, y: 320 }} columns={[
      { title: '工资项目', dataIndex: 'name' },
      { title: '金额（元）', render: (_, item) => visible ? item.amount : '***' },
      { title: '项目性质', render: (_, item) => kinds[item.item_type] ?? '待核对' },
    ]} />
}

export default function TaskSalaryReview({ task, refreshTotals }: { task: { id: number; period: string; status?: string }; refreshTotals?: () => void }) {
  const access = useRoleAccess(), alive = useCurrentPage(), visible = access.canView('payroll:view_amount', 'payroll')
  const [open, setOpen] = useState(false), [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null)
  const [rows, setRows] = useState<Row[]>([]), [total, setTotal] = useState(0), [page, setPage] = useState(1)
  const mayIssue = task.status === 'locked' && visible && access.can('payroll:issue_payslip')
  const mayAdjust = task.status === 'locked' && visible && access.can('payroll:read') && access.can('payroll:adjust')
  const mayReopen = task.status === 'locked' && visible && access.can('payroll:read') && access.can(PAYROLL_REOPEN)
  const [reopening, setReopening] = useState<(Row & { employee_id: number }) | null>(null)
  const [adjusting, setAdjusting] = useState<Row | null>(null)
  const [sickLeaveRow, setSickLeaveRow] = useState<Row | null>(null)
  const canAssessSickLeave = access.can('payroll:read') && access.can(SICK_LEAVE_ASSESS)
  const isDraft = (row: Row) => task.status === 'calculated' && row.status === 'draft'
  const [recipient, setRecipient] = useState<Row | null>(null)
  const [sending, setSending] = useState(false)
  const [notice, setNotice] = useState<{ type: 'success' | 'info' | 'error'; text: string } | null>(null)
  const pending = useRef(false)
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
  async function issue() {
    if (!alive() || !mayIssue || !recipient || recipient.payslip_issued !== false || pending.current) return
    const request = serial.current
    pending.current = true
    setSending(true)
    try {
      const result = await payrollApi.issuePayslip(recipient.id)
      if (!alive() || request !== serial.current) return
      setNotice({ type: result.already_issued ? 'info' : 'success', text: result.message })
    } catch (e) {
      if (!alive() || request !== serial.current) return
      setNotice({ type: 'error', text: e instanceof Error ? e.message : '工资条发放结果待核对，请查看最新发放情况。' })
    } finally {
      pending.current = false
      if (alive()) setSending(false)
    }
    setRecipient(null)
    await load(page, true)
  }
  function close() { serial.current++; setRecipient(null); setAdjusting(null); setReopening(null); setSickLeaveRow(null); setNotice(null); token.current = ''; setOpen(false); setRows([]); setTotal(0); setError(null) }
  function refreshAfterAdjustment() { void load(page, true); refreshTotals?.() }
  const amount = (v: string) => visible ? v : '***'
  return <>
    <Button type="link" size="small" onClick={() => void load(1, true)}>核对工资明细</Button>
    <Modal title={`${task.period}工资明细`} open={open} onCancel={close} footer={null} width={1100} destroyOnClose>
      <Alert type="info" message="以下是本次试算保留的明细。配置变化后请重新试算，锁定时会再次核对。" style={{ marginBottom: 12 }} />
      {notice && <Alert type={notice.type} message={notice.text} showIcon style={{ marginBottom: 12 }} />}
      {error ? <ErrorState error={error} onRetry={() => void load(1, true)} /> : <VirtualizedTable rowKey="id" dataSource={rows} loading={loading}
        scrollLabel="工资明细滚动区" viewport={{ x: 950, y: 435 }}
        pagination={{ current: page, pageSize: 50, total, onChange: n => void load(n), showSizeChanger: false }}
        columns={[{ title: '工号', dataIndex: 'employee_no' }, { title: '员工', dataIndex: 'employee_name' },
          { title: '应发（元）', render: (_, r) => amount(r.gross_pay) }, { title: '个税（元）', render: (_, r) => amount(r.tax) },
          { title: '实发含调整（元）', render: (_, r) => amount(r.final_net_pay) },
          ...(visible && rows.some(row => row.sick_leave) ? [{ title: '病假工资', render: (_: unknown, row: Row) => {
            if (!row.sick_leave) return '—'
            return <Space direction="vertical" size={0}>
              <span>{sickLeaveStatus(row.sick_leave)}</span>
              <Button type="link" size="small" disabled={loading} onClick={() => setSickLeaveRow(row)}>
                {canAssessSickLeave && isDraft(row) ? '核对病假工资' : '查看病假工资'}
              </Button>
            </Space>
          } }] : []),
          ...(mayAdjust ? [{ title: '工资调整', render: (_: unknown, r: Row) =>
            <Button size="small" disabled={loading} onClick={() => setAdjusting(r)}>办理工资调整</Button> }] : []),
          ...(mayReopen ? [{ title: '工资重开', render: (_: unknown, row: Row) => {
            const employeeId = row.employee_id
            if (row.period !== task.period || (row.status !== 'locked' && row.status !== 'adjusted')
              || typeof employeeId !== 'number' || !Number.isSafeInteger(employeeId) || employeeId <= 0) return '—'
            return <Button size="small" disabled={loading}
              onClick={() => setReopening({ ...row, employee_id: employeeId })}>办理工资重开</Button>
          } }] : []),
          ...(mayIssue ? [{ title: '工资条', render: (_: unknown, r: Row) => {
            if (r.payslip_issued === true) return '已发放'
            if (r.payslip_issued !== false) return '发放情况待核对'
            return <Button size="small" disabled={loading || sending} onClick={() => setRecipient(r)}>发放此人工资条</Button>
          } }] : [])]}
        expandable={{ expandedRowRender: row => <Space direction="vertical" style={{ width: '100%' }}>
          {task.status === 'calculated' && row.insurance_needs_refresh && <Alert type="warning" showIcon
            message={visible && row.insurance_message ? row.insurance_message : '工资依据有变化，请由可查看金额的薪资专员核对后重新试算。'} />}
          <SalaryAttendanceDates value={row.attendance_period} />
          <SalaryRateExplanation value={row.salary_rate_explanation} visible={visible} />
          <AnnualPayExplanation value={row.annual_explanation} visible={visible} />
          <SalaryItems row={row} visible={visible} />
        </Space> }} />}
    </Modal>
    {open && visible && sickLeaveRow?.sick_leave &&
      <SickLeavePayrollReview key={sickLeaveRow.id} detailId={sickLeaveRow.id}
        employee={sickLeaveRow.employee_name} draft={sickLeaveRow.sick_leave} isDraft={isDraft(sickLeaveRow)}
        close={() => setSickLeaveRow(null)} readAgain={() => { setSickLeaveRow(null); void load(page, true) }}
        saved={() => {
          setSickLeaveRow(null)
          setNotice({ type: 'success', text: '病假核对已保存。请返回算薪页，用原方案、月份和人员重新试算。' })
          void load(page, true)
        }} />}
    {open && mayReopen && reopening && <PayrollReopenReview key={`${task.id}-${reopening.id}`}
      taskId={task.id} employeeId={reopening.employee_id} detailId={reopening.id} period={task.period}
      title={`${task.period} ${reopening.employee_name}（${reopening.employee_no}）工资重开`}
      refreshCurrentDetail={() => { void load(page, true); refreshTotals?.() }}
      close={() => setReopening(null)} />}
    {open && mayAdjust && adjusting && <PayrollAdjustmentDialog key={adjusting.id} detailId={adjusting.id}
      name={adjusting.employee_name} employeeNo={adjusting.employee_no} period={task.period}
      close={() => setAdjusting(null)} refreshed={refreshAfterAdjustment} saved={() => {
        setAdjusting(null)
        setNotice({ type: 'success', text: '工资调整已登记，请核对调整后的实发金额。' })
        refreshAfterAdjustment()
      }} />}
    <Modal title="确认发放此人工资条？" open={open && mayIssue && !!recipient} onCancel={() => setRecipient(null)}
      okText="确认发放" cancelText="取消" onOk={() => void issue()} confirmLoading={sending}
      cancelButtonProps={{ disabled: sending }} closable={!sending} keyboard={!sending} maskClosable={!sending}>
      {recipient && <p>本次只向{recipient.employee_name}（{recipient.employee_no}）发放 {task.period} 的工资条。发放后，这名员工可在“我的工资条”查看。</p>}
    </Modal>
  </>
}
