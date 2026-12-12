import { Alert, Button, Input, Modal, Select, Space, Table } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, isWriteResultUnconfirmed } from '../api/client'
import { ErrorState } from './States'
import { useRoleAccess } from './RoleAccess'
import { useCurrentPage } from '../utils/use-current-page'

interface Adjustment { id: number; amount: string; reason: string }
interface Receipt { id: number; detail_id: number; adjust_type: string; amount: string }

// 工资记录保留四位小数。收据允许末尾补零，但不能用四舍五入掩盖金额差异。
function sameAmount(value: string, expected: string) {
  const normalize = (v: string) => v.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '').replace(/^(-?)0+(?=\d)/, '$1')
  return typeof value === 'string' && /^-?\d+(\.\d+)?$/.test(value) && normalize(value) === normalize(expected)
}

const uncertain = '暂时无法确认这笔调整是否已登记。请先查看最新调整记录，确认没有这笔调整后再登记。'

interface Detail {
  id: number; period: string; status: string; final_net_pay: string; amounts_hidden?: boolean
  adjustments: Adjustment[]
}
interface Props {
  detailId: number; name: string; employeeNo: string; period: string; close: () => void; saved: () => void
  refreshed?: () => void
}

export function PayrollAdjustmentDialog({ detailId, name, employeeNo, period, close, saved, refreshed }: Props) {
  const access = useRoleAccess(), alive = useCurrentPage()
  const allowed = access.can('payroll:read') && access.can('payroll:adjust') && access.canView('payroll:view_amount', 'payroll')
  const [detail, setDetail] = useState<Detail>(), [error, setError] = useState<unknown>()
  const [retry, setRetry] = useState<{ onSuccess?: () => void }>(), [busy, setBusy] = useState(false)
  const [type, setType] = useState('supplement'), [amount, setAmount] = useState(''), [reason, setReason] = useState('')
  const sending = useRef(false)
  useEffect(() => {
    let active = true
    setDetail(undefined); setError(undefined)
    if (!allowed) { setAmount(''); setReason(''); setType('supplement'); return }
    api.get<Detail>(`/v1/payroll/details/${detailId}`).then(result => {
      if (!active || !alive()) return
      if (result.id !== detailId || result.period !== period || !['locked', 'adjusted'].includes(result.status)
          || result.amounts_hidden || typeof result.final_net_pay !== 'string' || !/^-?\d+(\.\d+)?$/.test(result.final_net_pay) || !Array.isArray(result.adjustments)
          || new Set(result.adjustments.map(row => row.id)).size !== result.adjustments.length
          || result.adjustments.some(row => !Number.isSafeInteger(row.id) || row.id < 1
            || typeof row.amount !== 'string' || !/^-?\d+(\.\d+)?$/.test(row.amount) || typeof row.reason !== 'string')) {
        throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: '这份工资的调整记录未读完整，请重新核对。' })
      }
      setDetail(result)
      retry?.onSuccess?.()
    }).catch(e => { if (active && alive()) setError(e) })
    return () => { active = false }
  }, [alive, allowed, detailId, period, retry])
  const valid = /^\d{1,12}(\.\d{1,2})?$/.test(amount) && /[1-9]/.test(amount) && !!reason.trim()
  async function save() {
    if (!allowed || !detail || !valid || sending.current) return
    sending.current = true; setBusy(true)
    try {
      const signed = type === 'reversal' ? '-' + amount : amount
      const lastId = detail.adjustments.reduce((last, row) => Math.max(last, row.id), 0)
      const receipt = await api.post<Receipt>(`/v1/payroll/details/${detailId}/adjustments`, {
        adjust_type: type, amount: signed, reason: reason.trim(),
        expected_last_adjustment_id: lastId,
      })
      if (!receipt || !Number.isSafeInteger(receipt.id) || receipt.id <= lastId || receipt.detail_id !== detailId
          || receipt.adjust_type !== type || !sameAmount(receipt.amount, signed)) {
        throw new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: uncertain })
      }
      if (alive()) saved()
    } catch (e) {
      if (alive()) {
        setDetail(undefined)
        const rejected = e instanceof ApiError && e.status >= 400 && e.status < 500 && !isWriteResultUnconfirmed(e)
        if (!rejected || (e instanceof ApiError && e.status === 409)) { setAmount(''); setReason('') }
        setError(rejected ? e : new ApiError(200, { code: 'INCOMPLETE_RESPONSE', message: uncertain }))
      }
    } finally {
      sending.current = false
      if (alive()) setBusy(false)
    }
  }
  return <Modal title={`${name}（${employeeNo}） · ${period} 工资调整`} open={allowed}
    onCancel={() => { if (!sending.current) close() }} maskClosable={false} closable={!busy}
    footer={<Space><Button disabled={busy} onClick={close}>关闭</Button><Button type="primary"
      loading={busy} disabled={!detail || !valid} onClick={() => void save()}>确认登记</Button></Space>}>
    {error ? <Space direction="vertical">
        <ErrorState title="请核对工资调整记录" error={error} />
        <Button onClick={() => setRetry({ onSuccess: refreshed })}>查看最新调整记录</Button>
      </Space> : !detail ? <p>正在读取原工资和调整记录…</p> :
      <Space direction="vertical" style={{width: '100%'}}>
        <Alert type="info" message={`目前实发合计 ${detail.final_net_pay} 元`}
          description="登记后会更新实发合计，不会自动付款。请填写核对后的实发差额。补录计件时，请在原因中注明实际生产月份、工作部门、数量和当时的单价。" />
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
