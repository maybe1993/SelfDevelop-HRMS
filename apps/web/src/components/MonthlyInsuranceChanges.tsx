import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, Form, Input, Select, Space, Spin, Table } from 'antd'
import { coverageLabels, insuranceApi, type CoveragePart, type InsuranceChangeLine, type InsuranceChanges, type SiPolicy } from '../api/insurance'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { newRequestId } from '../utils/request-id'
import { useRoleAccess } from './RoleAccess'

const partNames = { si: '五险', hf: '公积金' }
type Changed = { status?: 'active' | 'stopped'; policy_id?: number; declared_base?: string }
type Values = { parts: CoveragePart[]; si?: Changed; hf?: Changed; reason: string }

function MonthDetail({ employee, month, policies, visible }: { employee: number; month: string; policies: SiPolicy[]; visible: boolean }) {
  const access = useRoleAccess()
  const [data, setData] = useState<InsuranceChanges>()
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [saveError, setSaveError] = useState('')
  const [form] = Form.useForm<Values>()
  const parts = Form.useWatch('parts', form) as CoveragePart[] | undefined
  const si = Form.useWatch(['si','status'], form), hf = Form.useWatch(['hf','status'], form)
  const request = useRef('')
  const alive = useRef(false)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => {
    let active = true
    setData(undefined); setError(''); setEditing(false)
    insuranceApi.changes(employee, month).then(result => {
      if (result.employee_id !== employee || result.effective_month !== month || !result.coverage?.si || !result.coverage.hf || !Array.isArray(result.items)) {
        throw new Error('员工或月份对应的参保资料未读完整，请重新核对。')
      }
      if (active) setData(result)
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : '暂时无法读取参保变更。') })
    return () => { active = false }
  }, [employee, month, refresh])
  async function save(v: Values) {
    if (!data || busy || !visible || !access.can('insurance:write') || !v.reason.trim() || !v.parts.length) return
    const components: InsuranceChangeLine[] = []
    for (const part of v.parts) {
      const line = v[part]
      if (!line?.status) return
      components.push(line.status === 'stopped' ? { component: part, status: 'stopped' } :
        { component: part, status: 'active', policy_id: line.policy_id, declared_base: line.declared_base?.trim() })
    }
    setBusy(true); setSaveError(''); setNotice('')
    try {
      const result = await insuranceApi.saveChanges({ employee_id: employee, effective_month: month, reason: v.reason.trim(),
        request_id: request.current || (request.current = newRequestId()), expected_configuration_token: data.configuration_token, components })
      if (alive.current) { setNotice(result.message); setEditing(false); setRefresh(n => n + 1) }
    } catch (e) { if (alive.current) setSaveError(e instanceof Error ? e.message : '本次变更尚未保存，请核对后重试。') }
    finally { if (alive.current) setBusy(false) }
  }
  if (error) return <Alert type="warning" message={error} action={<Button onClick={() => setRefresh(n => n + 1)}>重新读取</Button>} />
  if (!data) return <Spin />
  return <Space direction="vertical" style={{ width: '100%' }}>
    {notice && <Alert type="success" message={notice} />}
    {(['si','hf'] as const).map(part => {
      const line = data.coverage[part]
      return <p key={part}>{partNames[part]}：{coverageLabels[line.status] ?? '待核对'}{line.policy_name && '，' + line.policy_name}
        {visible && line.declared_base != null && line.declared_base !== '***' && '，申报基数 ' + line.declared_base + ' 元'}
        {line.review_message && <span>。{line.review_message}</span>}</p>
    })}
    {visible && access.can('insurance:write') && !editing && <Button type="primary" onClick={() => {
      form.resetFields(); setEditing(true); setSaveError(''); setNotice(''); request.current = newRequestId()
    }}>登记本月变更</Button>}
    {editing && <Form form={form} disabled={busy} preserve={false} layout="vertical" onFinish={save} onValuesChange={() => { request.current = newRequestId() }}>
      <Form.Item name="parts" label="变更项目" rules={[{ required: true, type: 'array', min: 1, message: '请至少选择一项' }]}>
        <Checkbox.Group options={[{ value: 'si', label: '五险' }, { value: 'hf', label: '公积金' }]} />
      </Form.Item>
      {(['si','hf'] as const).filter(part => parts?.includes(part)).map(part => <div key={part}>
        <Form.Item name={[part, 'status']} label={partNames[part] + '办理方式'} rules={[{ required: true, message: '请选择办理方式' }]}>
          <Select options={[{ value: 'active', label: '参缴或变更基数' }, { value: 'stopped', label: '停缴' }]} />
        </Form.Item>
        {(part === 'si' ? si : hf) === 'active' && <>
          <Form.Item name={[part, 'policy_id']} label={partNames[part] + '政策'} rules={[{ required: true, message: '请选择适用的参保政策' }]}>
            <Select options={policies.filter(p => p.status === 'active' && p.effective_from.slice(0, 7) <= month).map(p => ({ value: p.id, label: p.name + '（' + p.effective_from + ' 起）' }))} />
          </Form.Item>
          <Form.Item name={[part, 'declared_base']} label={partNames[part] + '申报基数（元）'} rules={[{ required: true, message: '请填写申报基数' },
            { validator: (_, v) => /^\d+(\.\d{1,2})?$/.test(v) && Number(v) > 0 ? Promise.resolve() : Promise.reject(new Error('请输入大于零的金额，最多保留两位小数')) }]}>
            <Input inputMode="decimal" />
          </Form.Item>
        </>}
      </div>)}
      <Form.Item name="reason" label="变更原因" rules={[{ required: true, whitespace: true, message: '请填写变更原因' }]}><Input.TextArea maxLength={500} /></Form.Item>
      {saveError && <Alert type="warning" message={saveError} action={<Button onClick={() => setRefresh(n => n + 1)}>重新核对</Button>} />}
      <Space><Button type="primary" htmlType="submit" loading={busy}>保存变更</Button><Button onClick={() => setEditing(false)}>取消</Button></Space>
    </Form>}
    <Table rowKey="id" size="small" dataSource={data.items} pagination={{ pageSize: 10 }} locale={{ emptyText: '暂无办理记录' }} columns={[
      { title: '生效月份', dataIndex: 'effective_month' }, { title: '办理内容', render: (_, r) => r.components.map(line => {
        const base = visible && line.declared_base != null && line.declared_base !== '***' ? '，基数 ' + line.declared_base + ' 元' : ''
        return partNames[line.component] + '：' + coverageLabels[line.status] + (line.policy_name ? '，' + line.policy_name : '') + base
      }).join('；') }, { title: '变更原因', render: (_, r) => visible && r.reason !== '***' ? r.reason : '已隐藏' },
    ]} />
  </Space>
}
export function MonthlyInsuranceChanges({ policies, visible }: { policies: SiPolicy[]; visible: boolean }) {
  const [employee, setEmployee] = useState<number>()
  const [month, setMonth] = useState('')
  const [people, setPeople] = useState<StaffOption[]>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setError(''); setPeople(undefined)
    loadStaffOptions('insurance-coverage').then(value => { if (current) setPeople(value) }, () => { if (current) setError('暂时无法读取可查看的员工。') })
    return () => { current = false }
  }, [attempt])
  return <Card size="small" title="按月办理参保变更">
    <p>请选择员工和实际生效月份，可以单独变更五险或公积金。明确停缴的项目从该月按零计算，未选择的项目沿用原安排。补办以前月份时，已锁定工资需由薪资专员另行调整。</p>
    {error && <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(n => n + 1)}>重试名单</Button>} />}
    <Space wrap style={{ marginBottom: 12 }}>
      <Space direction="vertical" size={2}><label htmlFor="insurance-change-person">员工</label>
      <Select id="insurance-change-person" aria-label="变更员工" allowClear showSearch optionFilterProp="label" style={{ minWidth: 220 }} placeholder="选择员工" loading={!people && !error}
        options={people?.map(p => ({ value: p.id, label: p.name + '（' + p.employee_no + '）' }))} value={employee} onChange={setEmployee} /></Space>
      <Space direction="vertical" size={2}><label htmlFor="insurance-change-month">生效月份</label>
      <Input id="insurance-change-month" aria-label="参保生效月份" type="month" value={month} onChange={e => setMonth(e.target.value)} /></Space>
    </Space>
    {employee && /^\d{4}-\d{2}$/.test(month) && <MonthDetail key={employee + ':' + month} employee={employee} month={month} policies={policies} visible={visible} />}
  </Card>
}
