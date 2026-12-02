import { useEffect, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Space, Spin } from 'antd'
import { portalApi, type SalaryAdjustmentBasis } from '../api/portal'

const payTypes: Record<string, string> = { monthly: '月薪', annual: '年薪' }
const money = /^\d+(?:\.\d{1,2})?$/
function BasisField(_props: { value?: SalaryAdjustmentBasis; onChange?: (value?: SalaryAdjustmentBasis) => void }) { return null }

export function salaryAdjustmentDetail(v: Record<string, unknown>) {
  const basis = v.salary_basis as SalaryAdjustmentBasis | undefined
  if (!basis || basis.effective_date !== v.adjust_date || !Object.hasOwn(payTypes, basis.salary_kind) ||
      !/^[a-f0-9]{64}$/.test(basis.expected_salary_version)) throw new Error('请先核对生效日期适用的工资方案。')
  const amount = String(v.adjust_amount ?? '').trim()
  if (!money.test(amount)) throw new Error('请填写新工资金额，最多保留两位小数。')
  return { effective_date: basis.effective_date, salary_kind: basis.salary_kind,
    expected_salary_version: basis.expected_salary_version, new_amount: amount, ...(v.detail ? { note: v.detail } : {}) }
}

export function SalaryAdjustmentFields() {
  const form = Form.useFormInstance()
  const selectedDate = Form.useWatch('adjust_date', form) as string | undefined
  const basis = Form.useWatch('salary_basis', form) as SalaryAdjustmentBasis | undefined
  const [problem, setProblem] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setProblem(''); form.setFieldValue('salary_basis', undefined)
    if (!selectedDate || !/^\d{4}-\d{2}-\d{2}$/.test(selectedDate)) return
    portalApi.salaryAdjustmentBasis(selectedDate).then(value => {
      if (!active) return
      if (value.effective_date !== selectedDate || !Object.hasOwn(payTypes, value.salary_kind) || !/^[a-f0-9]{64}$/.test(value.expected_salary_version)) {
        throw new Error('暂时无法确认这一天适用的工资方案，请联系 HR 核对。')
      }
      form.setFieldValue('salary_basis', value)
    }).catch(e => { if (active) setProblem(e instanceof Error ? e.message : '暂时无法核对工资方案，请再试一次。') })
    return () => { active = false }
  }, [selectedDate, attempt, form])
  const matched = basis?.effective_date && basis.effective_date === selectedDate ? basis : undefined
  return <>
    <Form.Item name="adjust_date" label="调薪生效日期" preserve={false} rules={[{ required: true, message: '请选择调薪生效日期' }]}>
      <Input type="date" onChange={() => { form.setFieldValue('adjust_amount', undefined); form.setFieldValue('salary_basis', undefined) }} />
    </Form.Item>
    <Form.Item name="salary_basis" noStyle preserve={false}><BasisField /></Form.Item>
    {problem && <Alert type="warning" message={problem} action={<Button onClick={() => setAttempt(n => n + 1)}>重新核对</Button>} />}
    {selectedDate && !problem && !matched && <p>正在核对所选日期适用的工资方案。</p>}
    {matched && <Form.Item name="adjust_amount" label={'调整后' + payTypes[matched.salary_kind] + '（元）'} preserve={false}
      rules={[{ required: true, message: '请填写调整后的金额' }, { pattern: money, message: '请填写金额，最多保留两位小数' }]}>
      <Input inputMode="decimal" placeholder="请输入人民币金额" />
    </Form.Item>}
    <p>批准后从所选日期起按新金额计薪，已锁定的工资保留。年薪的发放月份和分配比例继续沿用原方案。</p>
  </>
}

function Amount({ value }: { value: unknown }) {
  if (value === '***') return <>已隐藏</>
  if (typeof value !== 'string' && typeof value !== 'number' || !money.test(String(value))) return <>未记录</>
  return <>{String(value)} 元</>
}

export function SalaryAdjustmentResult({ id, edit, close, saved }: { id: number; edit: boolean; close: () => void; saved: () => void }) {
  const [row, setRow] = useState<Awaited<ReturnType<typeof portalApi.requestDetail>>>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const { message } = App.useApp()
  useEffect(() => {
    let active = true
    portalApi.requestDetail(id).then(value => {
      if (value.business_type !== 'salary_adjust') throw new Error('请重新打开这份调薪申请。')
      if (active) setRow(value)
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : '暂时无法读取调薪申请。') })
    return () => { active = false }
  }, [id])
  const editing = edit && row?.instance_id === id && row.status === 'rejected' && row.can_resubmit === true
  const effect = row?.salary_adjust_effect
  async function submit(values: Record<string, unknown>) {
    if (!editing || busy) return
    setError(''); setBusy(true)
    try { const reply = await portalApi.resubmitRequest(id, salaryAdjustmentDetail(values)); message.success(reply.message); saved(); close() }
    catch (e) { setError(e instanceof Error ? e.message : '暂时无法重新提交。') }
    finally { setBusy(false) }
  }
  return <Modal open title={editing ? '核对调薪后重新提交' : '调薪申请详情'} onCancel={() => { if (!busy) close() }}
    footer={editing ? <Button type="primary" loading={busy} onClick={() => form.submit()}>重新提交调薪申请</Button> : null}>
    {error && <Alert type="warning" message={error} />}
    {row?.instance_id === id && row.resubmit_message && <Alert type="info" message={row.resubmit_message} />}
    {!row && !error && <Spin />}
    {row && <Space direction="vertical">
      {typeof row.form.effective_date === 'string' && <p>申请生效日期：{row.form.effective_date}</p>}
      <p>申请调整后的{payTypes[String(row.form.salary_kind)] ?? '工资'}：<Amount value={row.form.new_amount} /></p>
      {typeof row.form.note === 'string' && row.form.note && <p>申请说明：{row.form.note}</p>}
      {effect ? <Alert type="success" message="已登记调薪" description={<>
        生效日期：{effect.effective_date}。调整后的{payTypes[effect.salary_kind] ?? '工资'}：<Amount value={effect.new_amount} />。
      </>} /> : <p>{row.status === 'pending' ? '申请正在审批，尚未登记调薪。' : '这份申请没有可查的调薪办理记录。'}</p>}
      {row.timeline.filter(step => step.action === 'reject' && step.comment).map((step,i) => <p key={i}>驳回说明：{step.comment}</p>)}
      {editing && <Form form={form} layout="vertical" disabled={busy} onFinish={submit} initialValues={{
        adjust_date: typeof row.form.effective_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(row.form.effective_date) ? row.form.effective_date : undefined,
        detail: row.form.note === '***' ? '' : row.form.note,
      }}>
        <SalaryAdjustmentFields />
        <Form.Item name="detail" label="申请说明"><Input.TextArea maxLength={500} /></Form.Item>
      </Form>}
    </Space>}
  </Modal>
}
