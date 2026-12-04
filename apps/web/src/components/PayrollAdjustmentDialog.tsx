import { Alert, Button, Input, Modal, Select, Space, Table } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { ErrorState } from './States'
import { useRoleAccess } from './RoleAccess'
import { useCurrentPage } from '../utils/use-current-page'

interface Adjustment { id: number; amount: string; reason: string }
interface Detail {
  id: number; period: string; status: string; final_net_pay: string; amounts_hidden?: boolean
  adjustments: Adjustment[]
}
interface Props {
  detailId: number; name: string; employeeNo: string; period: string; close: () => void; saved: () => void
}

export function PayrollAdjustmentDialog({ detailId, name, employeeNo, period, close, saved }: Props) {
  const access = useRoleAccess(), alive = useCurrentPage()
  const allowed = access.can('payroll:adjust') && access.canView('payroll:view_amount', 'payroll')
  const [detail, setDetail] = useState<Detail>(), [error, setError] = useState<unknown>()
  const [attempt, setAttempt] = useState(0), [busy, setBusy] = useState(false)
  const [type, setType] = useState('supplement'), [amount, setAmount] = useState(''), [reason, setReason] = useState('')
  const sending = useRef(false)
  useEffect(() => {
    let active = true
    setDetail(undefined); setError(undefined)
    if (allowed) api.get<Detail>(`/v1/payroll/details/${detailId}`).then(result => {
      if (!active) return
      if (result.id !== detailId || result.period !== period || !['locked', 'adjusted'].includes(result.status)
          || result.amounts_hidden || !/^-?\d+(\.\d+)?$/.test(result.final_net_pay) || !Array.isArray(result.adjustments)
          || result.adjustments.some(row => !Number.isSafeInteger(row.id) || row.id < 1)) {
        throw new Error('这份工资的调整记录未读完整，请重新核对。')
      }
      setDetail(result)
    }).catch(e => { if (active) setError(e) })
    return () => { active = false }
  }, [allowed, detailId, period, attempt])
  const valid = /^\d{1,12}(\.\d{1,2})?$/.test(amount) && /[1-9]/.test(amount) && !!reason.trim()
  async function save() {
    if (!allowed || !detail || !valid || sending.current) return
    sending.current = true; setBusy(true)
    try {
      await api.post(`/v1/payroll/details/${detailId}/adjustments`, {
        adjust_type: type, amount: type === 'reversal' ? '-' + amount : amount, reason: reason.trim(),
        expected_last_adjustment_id: detail.adjustments.reduce((last, row) => Math.max(last, row.id), 0),
      })
      if (alive()) saved()
    } catch (e) {
      if (alive()) { setDetail(undefined); setError(e) }
    } finally {
      sending.current = false
      if (alive()) setBusy(false)
    }
  }
  return <Modal title={`${name}（${employeeNo}） · ${period} 工资调整`} open={allowed}
    onCancel={() => { if (!sending.current) close() }} maskClosable={false} closable={!busy}
    footer={<Space><Button disabled={busy} onClick={close}>关闭</Button><Button type="primary"
      loading={busy} disabled={!detail || !valid} onClick={() => void save()}>确认登记</Button></Space>}>
    {error ? <ErrorState error={error} onRetry={() => setAttempt(n => n + 1)} /> : !detail ? <p>正在读取原工资和调整记录…</p> :
      <Space direction="vertical" style={{width: '100%'}}>
        <Alert type="info" message={`目前实发合计 ${detail.final_net_pay} 元`}
          description="请填写核对后的实发差额。补录计件时，请在原因中注明实际生产月份、工作部门、数量和当时的单价。" />
        {!!detail.adjustments.length && <Table size="small" rowKey="id" pagination={{pageSize: 5}} dataSource={detail.adjustments}
          columns={[{title: '已登记调整（元）', dataIndex: 'amount'}, {title: '原因', dataIndex: 'reason'}]} />}
        <label>调整方式 <Select aria-label="调整方式" value={type} onChange={setType} disabled={busy}
          options={[{value:'supplement', label:'补发'}, {value:'reversal', label:'扣回'}]} /></label>
        <label>金额（元）<Input aria-label="调整金额" inputMode="decimal" value={amount}
          onChange={e => setAmount(e.target.value)} disabled={busy} placeholder="填写正数，最多两位小数" /></label>
        <label>调整原因和依据<Input.TextArea aria-label="调整原因和依据" value={reason} maxLength={500}
          onChange={e => setReason(e.target.value)} disabled={busy} /></label>
      </Space>}
  </Modal>
}
