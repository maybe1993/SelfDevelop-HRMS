import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Checkbox, DatePicker, Form, Input, InputNumber, Modal, Radio, Select, Space, Table, Typography } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { RoleButton, RoleModal, useRoleAccess } from './RoleAccess'

type Bracket = { lower: string; upper: string | null; rate: string; quick_deduction: string }
type Policy = { id: number; name: string; effective_from: string; source: string; parameters: { monthly_threshold: string; brackets: Bracket[] } }
type InputRow = { id: number; employee_id: number; employee_name?: string; employee_no?: string; period: string; version: number; policy_id: number; reason: string }
type Basis = { employed_months: number | '***'; hire_date: string; ledger: (Record<string, string | number | null> & { verified: boolean }) | null }
const additional = [['children_education', '子女教育'], ['continuing_education', '继续教育'], ['serious_illness', '大病医疗（年度汇算，本月填0）'], ['housing_loan_interest', '住房贷款利息'], ['housing_rent', '住房租金'], ['elderly_support', '赡养老人'], ['infant_care', '3岁以下婴幼儿照护']]
const balances = [['cumulative_income', '本年累计收入'], ['cumulative_tax_free', '其中累计免税收入'], ['cumulative_special_deduction', '累计个人社保公积金'], ['cumulative_special_additional', '累计专项附加扣除'], ['cumulative_other_deduction', '累计其他依法扣除'], ['cumulative_tax_paid', '累计已扣个税']]
const moneyRule = { required: true, pattern: /^\d+(\.\d{1,4})?$/, message: '请填写金额，没有请明确填0，最多4位小数' }
function rateFromPercent(value: string) {
  const [whole, fraction = ''] = value.split('.')
  const digits = whole.padStart(2, '0') + fraction
  return `${digits.slice(0, -fraction.length - 2) || '0'}.${digits.slice(-fraction.length - 2)}`
}
function percentFromRate(value: string) {
  const [whole, fraction = ''] = value.split('.')
  const digits = whole + fraction.padEnd(2, '0'); const position = whole.length + 2
  const tail = digits.slice(position).replace(/0+$/, '')
  return digits.slice(0, position).replace(/^0+(?=\d)/, '') + (tail ? `.${tail}` : '')
}
async function allPolicies() {
  const rows: Policy[] = []; let total: number | null = null
  for (let page = 1; ; page++) {
    const r = await api.get<{ total: number; items: Policy[] }>(`/v1/payroll/tax/policies?page=${page}&page_size=200`)
    if (!Number.isInteger(r.total) || !Array.isArray(r.items) || (total !== null && total !== r.total)) throw Error('个税参数未完整读取，请重试')
    total = r.total; rows.push(...r.items)
    if (rows.length > total || new Set(rows.map(x => x.id)).size !== rows.length || (!r.items.length && rows.length < total)) throw Error('个税参数有变化，请重新读取')
    if (rows.length === total) return rows
  }
}

export default function PayrollTaxPanel() {
  const access = useRoleAccess(); const { message } = App.useApp()
  const [open, setOpen] = useState(false); const [policyOpen, setPolicyOpen] = useState(false); const [inputOpen, setInputOpen] = useState(false)
  const [period, setPeriod] = useState(dayjs().format('YYYY-MM')); const [page, setPage] = useState(1)
  const [policies, setPolicies] = useState<Policy[]>([]); const [rows, setRows] = useState<InputRow[]>([]); const [total, setTotal] = useState(0)
  const [busy, setBusy] = useState(false); const [loading, setLoading] = useState(false); const [error, setError] = useState('')
  const [staff, setStaff] = useState<StaffOption[]>([]); const [staffReady, setStaffReady] = useState(false); const [staffError, setStaffError] = useState('')
  const [basis, setBasis] = useState<Basis | null>(null); const [basisError, setBasisError] = useState('')
  const [policyForm] = Form.useForm(); const [inputForm] = Form.useForm()
  const employee = Form.useWatch('employee_id', inputForm); const openingMode = Form.useWatch('opening_mode', inputForm)
  const alive = useRef(true); const sequence = useRef(0); const staffSequence = useRef(0); const basisSequence = useRef(0)
  useEffect(() => { alive.current = true; return () => { alive.current = false; sequence.current++; staffSequence.current++; basisSequence.current++ } }, [])
  const load = useCallback(async () => {
    const key = ++sequence.current; setLoading(true); setError(''); setRows([]); setPolicies([]); setTotal(0)
    try {
      const [ps, r] = await Promise.all([allPolicies(), api.get<{ total: number; items: InputRow[] }>(`/v1/payroll/tax/inputs?period=${period}&page=${page}&page_size=100`)])
      if (!alive.current || key !== sequence.current) return
      if (!Number.isInteger(r.total) || !Array.isArray(r.items)) throw Error('员工个税资料未完整读取')
      setPolicies(ps); setRows(r.items); setTotal(r.total)
    } catch (e) { if (alive.current && key === sequence.current) setError(e instanceof Error ? e.message : '暂时无法读取个税资料，请重试') }
    finally { if (alive.current && key === sequence.current) setLoading(false) }
  }, [period, page])
  useEffect(() => { if (open) void load(); return () => { sequence.current++ } }, [open, load])
  const readStaff = async () => {
    const key = ++staffSequence.current; setStaff([]); setStaffReady(false); setStaffError('')
    try { const items = await loadStaffOptions('payroll-tax'); if (alive.current && key === staffSequence.current) { setStaff(items); setStaffReady(true) } }
    catch (e) { if (alive.current && key === staffSequence.current) setStaffError(e instanceof Error ? e.message : '员工名单读取失败，请重试') }
  }
  useEffect(() => {
    const key = ++basisSequence.current; setBasis(null); setBasisError('')
    if (!inputOpen || !employee) return
    inputForm.resetFields(['opening', 'months_paid', 'confirmed', 'additional', 'other', 'reason', 'opening_mode'])
    inputForm.setFieldsValue({ opening_mode: 'opening', additional: { serious_illness: '0' } })
    api.get<Basis>(`/v1/payroll/tax/employees/${employee}/basis?period=${period}`).then(r => {
      if (alive.current && key === basisSequence.current) setBasis(r)
    }).catch(e => { if (alive.current && key === basisSequence.current) setBasisError(e instanceof Error ? e.message : '无法核对入职及累计资料') })
    return () => { basisSequence.current++ }
  }, [inputOpen, employee, period])
  const closeInput = () => { staffSequence.current++; basisSequence.current++; setInputOpen(false); setStaff([]); setStaffReady(false); setBasis(null); inputForm.resetFields() }
  const startInput = () => { inputForm.resetFields(); setInputOpen(true); inputForm.setFieldsValue({ opening_mode: 'opening', additional: { serious_illness: '0' } }); void readStaff() }
  const savePolicy = async () => {
    const v = await policyForm.validateFields().catch(() => null); if (!v || !access.can()) return; setBusy(true)
    try {
      await api.post('/v1/payroll/tax/policies', { name: v.name, effective_from: v.effective_from.format('YYYY-MM-DD'), source: v.source,
        parameters: { monthly_threshold: v.threshold, brackets: v.brackets.map((x: { lower: string; upper?: string; percent: string; quick: string }) => ({ lower: x.lower, upper: x.upper || null, rate: rateFromPercent(x.percent), quick_deduction: x.quick })) } })
      if (!alive.current) return; setPolicyOpen(false); message.success('个税参数已保存。请为员工明确选择本次采用的参数。'); await load()
    } catch (e) { if (alive.current) message.error(e instanceof Error ? e.message : '个税参数未保存，请重试') }
    finally { if (alive.current) setBusy(false) }
  }
  const saveInput = async () => {
    const v = await inputForm.validateFields().catch(() => null); if (!v || !access.can() || !staffReady || !basis || !staff.some(x => x.id === v.employee_id)) return; setBusy(true)
    try {
      const result = await api.post<{ unchanged: boolean }>('/v1/payroll/tax/inputs', { employee_id: v.employee_id, period, policy_id: v.policy_id, reason: v.reason,
        parameters: { tax_method: 'resident_cumulative', special_additional: v.additional, other_deduction: v.other,
          opening: v.opening_mode === 'ledger' ? null : { ...v.opening, months_paid: v.months_paid } } })
      if (!alive.current) return; closeInput(); message.success(result.unchanged ? '资料与当前版本一致，本次未新增版本。' : '本次核对资料已保存并采用，旧版本保留。已有工资草稿需重新试算。'); await load()
    } catch (e) { if (alive.current) message.error(e instanceof Error ? e.message : '核对资料未保存，请重试') }
    finally { if (alive.current) setBusy(false) }
  }
  const defaultBrackets = [['0', '36000', '3', '0'], ['36000', '144000', '10', '2520'], ['144000', '300000', '20', '16920'], ['300000', '420000', '25', '31920'], ['420000', '660000', '30', '52920'], ['660000', '960000', '35', '85920'], ['960000', '', '45', '181920']].map(([lower, upper, percent, quick]) => ({ lower, upper, percent, quick }))
  const closePanel = () => { closeInput(); setPolicyOpen(false); setOpen(false) }
  return <>
    <Button style={{ marginBottom: 16 }} onClick={() => setOpen(true)}>个税资料</Button>
    <Modal title="工资个税资料" width={1080} open={open} onCancel={closePanel} footer={<Button onClick={closePanel}>关闭</Button>} destroyOnClose>
      <Space direction="vertical" style={{ width: '100%' }}>
        {!access.canView('payroll:view_amount', 'payroll') && <Alert type="info" showIcon message="当前账号不能查看员工个税金额和填写说明，这些内容以“***”显示；公司统一税档参数仍可查看。" />}
        <Alert type="info" showIcon message="先核对政策、员工扣除及历史累计，再试算工资" description="试算不记入年度累计，锁定才记账。资料或其他工资任务改变累计后，旧草稿需重新试算；已锁定工资保持原样。这里只处理居民个人工资薪金累计预扣。" />
        <Space wrap><DatePicker picker="month" allowClear={false} value={dayjs(period)} onChange={v => { if (v) { closeInput(); setPage(1); setPeriod(v.format('YYYY-MM')) } }} />
          <Button onClick={() => void load()} loading={loading}>重读个税资料</Button>
          <RoleButton onClick={() => { policyForm.resetFields(); setPolicyOpen(true); policyForm.setFieldsValue({ threshold: '5000', effective_from: dayjs().startOf('month'), brackets: defaultBrackets }) }}>另存个税参数</RoleButton>
          <RoleButton disabled={loading || !!error || !policies.length} onClick={startInput}>核对员工个税</RoleButton></Space>
        {error && <Alert type="error" message={error} />}
        <Typography.Title level={5}>员工核对版本（{period}）</Typography.Title>
        <Table rowKey="id" size="small" loading={loading} dataSource={rows} pagination={{ current: page, pageSize: 100, total, onChange: setPage }} columns={[
          { title: '员工', render: (_, r) => `${r.employee_no || ''} ${r.employee_name || '员工资料待核对'}` },
          { title: '版本', dataIndex: 'version', render: v => `第${v}版` }, { title: '采用参数', dataIndex: 'policy_id', render: id => policies.find(x => x.id === id)?.name || '参数未完整读取' },
          { title: '核对说明', dataIndex: 'reason' }]} />
        <Typography.Title level={5}>已保存个税参数</Typography.Title>
        <Table rowKey="id" size="small" dataSource={policies} pagination={{ pageSize: 10 }} columns={[{ title: '名称', dataIndex: 'name' }, { title: '生效日期', dataIndex: 'effective_from' }, { title: '政策依据', dataIndex: 'source' }]}
          expandable={{ expandedRowRender: r => <><Typography.Paragraph>每月减除费用：{r.parameters.monthly_threshold}元</Typography.Paragraph>
            <Table rowKey="lower" size="small" dataSource={r.parameters.brackets} pagination={false} columns={[{ title: '下限（元）', dataIndex: 'lower' }, { title: '上限（元）', dataIndex: 'upper', render: v => v ?? '不设上限' }, { title: '税率', dataIndex: 'rate', render: v => `${percentFromRate(v)}%` }, { title: '速算扣除数（元）', dataIndex: 'quick_deduction' }]} /></> }} />
      </Space>
    </Modal>
    <RoleModal title="另存个税参数" width={1000} open={policyOpen} onCancel={() => setPolicyOpen(false)} onOk={() => void savePolicy()} confirmLoading={busy} okText="保存新参数" destroyOnClose>
      <Form form={policyForm} layout="vertical">
        <Alert type="info" message="表中预填居民工资薪金常用税档，须由HR核对有效政策与生效月份后保存。保存不会自动改变员工采用的参数。" />
        <Form.Item name="name" label="参数名称" rules={[{ required: true }]}><Input maxLength={100} /></Form.Item>
        <Form.Item name="effective_from" label="生效日期" rules={[{ required: true }]}><DatePicker /></Form.Item>
        <Form.Item name="threshold" label="每月减除费用（元）" rules={[moneyRule]}><Input /></Form.Item>
        <Form.Item name="source" label="政策依据及核对说明" rules={[{ required: true }]}><Input.TextArea maxLength={500} /></Form.Item>
        <Form.List name="brackets">{fields => <>{fields.map(f => <Space key={f.key} align="baseline" wrap>
          <Form.Item name={[f.name, 'lower']} label={`第${f.name + 1}档下限（元）`} rules={[moneyRule]}><Input style={{ width: 170 }} /></Form.Item>
          <Form.Item name={[f.name, 'upper']} label="上限（末档留空）"><Input style={{ width: 170 }} /></Form.Item>
          <Form.Item name={[f.name, 'percent']} label="税率（%）" rules={[moneyRule]}><Input style={{ width: 120 }} /></Form.Item>
          <Form.Item name={[f.name, 'quick']} label="速算扣除数（元）" rules={[moneyRule]}><Input style={{ width: 170 }} /></Form.Item>
        </Space>)}</>}</Form.List>
        <Form.Item name="confirmed" valuePropName="checked" rules={[{ validator: (_, v) => v ? Promise.resolve() : Promise.reject(Error('请先核对政策')) }]}><Checkbox>已核对政策及生效日期</Checkbox></Form.Item>
      </Form>
    </RoleModal>
    <RoleModal title={`核对${period}员工个税`} width={900} open={inputOpen} onCancel={closeInput} onOk={() => void saveInput()} okText="保存新版本并采用" confirmLoading={busy} okButtonProps={{ disabled: !staffReady || !basis || !!basisError }} destroyOnClose>
      <Form form={inputForm} layout="vertical">
        {staffError && <Alert type="error" message={staffError} action={<Button onClick={() => void readStaff()}>重读员工名单</Button>} />}
        <Form.Item name="employee_id" label="员工" rules={[{ required: true }]}><Select showSearch optionFilterProp="label" loading={!staffReady && !staffError} disabled={!staffReady} options={staff.map(x => ({ value: x.id, label: `${x.employee_no} ${x.name}` }))} /></Form.Item>
        {basisError && <Alert type="error" message={basisError} />}
        {basis && <Alert type="info" message={`入职日期${basis.hire_date}，本年截至本月连续任职${basis.employed_months}个月。跨年、离职或历史资料有疑问时先核对档案。`} />}
        <Form.Item name="policy_id" label="本月采用的个税参数" rules={[{ required: true }]}><Select options={policies.map(x => ({ value: x.id, label: `${x.name}（${x.effective_from}生效）` }))} /></Form.Item>
        <Typography.Title level={5}>本月由HR核定的扣除金额（元）</Typography.Title>
        <Button style={{ marginBottom: 12 }} onClick={() => inputForm.setFieldsValue({ additional: Object.fromEntries(additional.map(([k]) => [k, '0'])), other: '0' })}>本月均无附加或其他扣除，填0</Button>
        {additional.map(([key, label]) => <Form.Item key={key} name={['additional', key]} label={label} rules={[moneyRule]}><Input disabled={key === 'serious_illness'} /></Form.Item>)}
        <Form.Item name="other" label="本月其他依法扣除（元）" rules={[moneyRule]}><Input /></Form.Item>
        <Form.Item name="opening_mode" label="年度历史累计依据" rules={[{ required: true }]}><Radio.Group><Radio value="ledger" disabled={!basis?.ledger?.verified}>采用已有已核对累计</Radio><Radio value="opening">首次或旧累计核对</Radio></Radio.Group></Form.Item>
        {openingMode === 'opening' && <>
          <Alert type="warning" message="历史累计不是本月金额。不能因系统没有旧记录就默认本年为0；填报需有原工资或申报依据。" />
          <Space wrap style={{ marginTop: 12, marginBottom: 12 }}>
            <Button onClick={() => inputForm.setFieldsValue({ opening: Object.fromEntries(balances.map(([k]) => [k, '0'])), months_paid: 0 })}>已确认本年无历史，填0</Button>
            <Button disabled={!basis?.ledger} onClick={() => inputForm.setFieldsValue({ opening: Object.fromEntries(balances.map(([k]) => [k, basis?.ledger?.[k] ?? undefined])), months_paid: basis?.ledger?.months_paid })}>带入现有累计供核对</Button>
          </Space>
          {balances.map(([key, label]) => <Form.Item key={key} name={['opening', key]} label={`${label}（元）`} rules={[moneyRule]}><Input /></Form.Item>)}
          <Form.Item name="months_paid" label="历史累计最后处理月份（0表示本年尚未处理）" rules={[{ required: true }]}><InputNumber min={0} max={12} precision={0} /></Form.Item>
        </>}
        <Form.Item name="reason" label="核对说明及资料依据" rules={[{ required: true }]}><Input.TextArea maxLength={500} /></Form.Item>
        <Form.Item name="confirmed" valuePropName="checked" rules={[{ validator: (_, v) => v ? Promise.resolve() : Promise.reject(Error('请先确认核对资料')) }]}><Checkbox>已确认适用居民工资薪金累计预扣，并核对本月扣除、任职月份和年度历史累计</Checkbox></Form.Item>
      </Form>
    </RoleModal>
  </>
}
