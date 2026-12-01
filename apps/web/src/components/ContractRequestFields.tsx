import { useEffect, useState } from 'react'
import { Alert, Button, Descriptions, Form, Input, InputNumber, Select } from 'antd'
import { portalApi, type MyContract } from '../api/portal'

export const contractActions: Record<string, string> = { sign: '签订', renew: '续签', amend: '变更', terminate: '解除' }
export const contractCategories: Record<string, string> = {
  labor: '劳动合同（初签）', labor_renewal: '劳动合同（续签）', intern: '实习协议', part_time: '兼职协议',
  labor_service: '劳务协议', confidentiality: '保密协议', non_compete: '竞业限制协议', other: '其他协议',
}
const types: Record<string, string> = { fixed_term: '固定期限', open_ended: '无固定期限' }
const terms: Record<string, string> = {
  contract_no: '合同编号', contract_type: '合同期限类型', contract_category: '合同性质', start_date: '开始日期',
  end_date: '结束日期', signed_date: '签订日期', probation_months: '试用期（月）', renewal_count: '续签次数',
  terminated: '已解除', terminated_date: '解除日期', remark: '合同备注',
}
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }))
const inputs = ['contract_no', 'contract_type', 'contract_category', 'start_date', 'end_date', 'signed_date', 'probation_months', 'remark']
const shape: Record<string, string[]> = {
  sign: inputs.filter(k => k !== 'remark'),
  renew: ['start_date', 'end_date', 'signed_date', 'probation_months', 'remark'],
  amend: inputs.filter(k => k !== 'contract_no'),
  terminate: ['remark'],
}

export function contractDetail(values: Record<string, unknown>): Record<string, unknown> {
  const op = String(values.contract_action)
  if (!Object.hasOwn(contractActions, op)) throw new Error('请选择合同办理事项。')
  const detail: Record<string, unknown> = { contract_action: op }
  if (op !== 'sign') {
    const match = /^(\d+):([a-f0-9]{64})$/.exec(String(values.contract_source))
    if (!match || !Number.isSafeInteger(Number(match[1])) || Number(match[1]) <= 0) throw new Error('请重新选择要办理的本人合同。')
    detail.contract_id = Number(match[1]); detail.expected_contract_version = match[2]
  }
  for (const k of shape[op]) {
    const v = values['contract_input_' + k]
    if (k === 'end_date' && values.contract_input_contract_type === 'open_ended') continue
    if (v !== undefined && v !== null && String(v).trim()) detail[k] = typeof v === 'string' ? v.trim() : v
  }
  if (op === 'amend' && !shape.amend.some(k => Object.hasOwn(detail, k))) throw new Error('请至少填写一项要变更的合同内容。')
  if (values.detail) detail.note = values.detail
  return detail
}

export function ContractTerms({ title, value, hideRemark = false }: { title?: string; value: Record<string, unknown>; hideRemark?: boolean }) {
  return <Descriptions title={title} size="small" column={1} bordered items={Object.entries(terms)
    .filter(([key]) => Object.hasOwn(value, key)).map(([key, label]) => {
      const v = value[key]
      let text = v == null || v === '' ? '未填写' : String(v)
      if (key === 'end_date' && v === null && value.contract_type === 'open_ended') text = '无固定期限'
      if (typeof v === 'boolean') text = v ? '是' : '否'
      if (key === 'contract_type' && v) text = types[String(v)] ?? '待 HR 核对'
      if (key === 'contract_category' && v) text = contractCategories[String(v)] ?? '待 HR 核对'
      if (v === '***' || (key === 'remark' && hideRemark)) text = '已隐藏'
      return { key, label, children: text }
    })} />
}

export function ContractRequestFields() {
  const form = Form.useFormInstance()
  const op = Form.useWatch('contract_action', form) as string | undefined
  const source = Form.useWatch('contract_source', form) as string | undefined
  const term = Form.useWatch('contract_input_contract_type', form)
  const [contracts, setContracts] = useState<MyContract[]>()
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [loadedAttempt, setLoadedAttempt] = useState(-1)
  useEffect(() => {
    if (!op || op === 'sign') return
    let active = true
    setError(false); setContracts(undefined)
    portalApi.contracts().then(rows => {
      if (!Array.isArray(rows)) throw new Error()
      if (active) { setContracts(rows); setLoadedAttempt(attempt) }
    }).catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [op, attempt])
  const selectable = (contracts ?? []).filter(row => (op === 'amend' || !row.terminated) && row.id && row.contract_version)
  const selected = selectable.find(row => row.id + ':' + row.contract_version === source)
  const canChangeDates = !(op === 'amend' && selected?.terminated)
  const showEnd = term !== 'open_ended' && !(op === 'amend' && selected?.contract_type === 'open_ended' && term !== 'fixed_term')
  const required = (label: string) => [{ required: true, message: '请填写' + label }]
  const field = (name: string, node: React.ReactNode, needed = false) =>
    <Form.Item key={name} name={'contract_input_' + name} label={terms[name]} preserve={false}
      rules={needed ? required(terms[name]) : []}>{node}</Form.Item>
  return <>
    <Form.Item name="contract_action" label="办理事项" preserve={false} rules={required('办理事项')}>
      <Select placeholder="选择办理事项" options={options(contractActions)} onChange={() => {
        form.setFieldValue('contract_source', undefined)
        for (const k of inputs) form.setFieldValue('contract_input_' + k, undefined)
      }} />
    </Form.Item>
    {op && op !== 'sign' && <>
      {error && <Alert type="warning" message="暂时无法读取本人合同。" action={<Button onClick={() => setAttempt(n => n + 1)}>重试</Button>} />}
      <Form.Item name="contract_source" label="原合同" preserve={false} rules={[{ required: true, message: '请选择本人合同' },
        { validator: (_, v) => !v || selected && loadedAttempt === attempt ? Promise.resolve() : Promise.reject(new Error('请核对后重新选择本人合同')) }]}>
        <Select loading={!contracts && !error} disabled={!contracts || error} placeholder="选择要办理的合同" notFoundContent="没有可办理的本人合同"
          options={selectable.map(row => ({ value: row.id + ':' + row.contract_version, label: row.contract_no + (row.terminated ? '（已解除）' : '') }))} />
      </Form.Item>
      {selected && <ContractTerms title="当前合同内容" value={{ ...selected }} />}
    </>}
    {op === 'sign' && field('contract_no', <Input maxLength={64} />, true)}
    {(op === 'amend' || op === 'renew') && <Alert type="info" message={op === 'renew' ? '批准后会另存一份续签合同，原合同保留。' : '只填写需要变更的项目，审批通过后可以查阅变更前后的内容。'} />}
    {op === 'amend' && selected?.terminated && <p>合同已解除，可以更正合同性质、签订日期、试用期或备注。</p>}
    {op === 'terminate' && <Alert type="info" message="批准当天办理合同解除，原合同保留在合同记录中。" />}
    {op && op !== 'terminate' && <>
      {canChangeDates && field('contract_type', <Select allowClear={op === 'amend'} options={options(types)} />, op !== 'amend')}
      {(op === 'sign' || op === 'amend') && field('contract_category', <Select allowClear options={options(contractCategories)} placeholder={op === 'sign' ? '默认劳动合同（初签）' : '保留原性质'} />)}
      {canChangeDates && field('start_date', <Input type="date" />, op !== 'amend')}
      {canChangeDates && showEnd && field('end_date', <Input type="date" />, term === 'fixed_term' && (op !== 'amend' || selected?.contract_type !== 'fixed_term'))}
      {field('signed_date', <Input type="date" />)}
      {field('probation_months', <InputNumber min={0} max={72} precision={0} />)}
    </>}
    {op && op !== 'sign' && field('remark', <Input.TextArea maxLength={500} />)}
  </>
}
