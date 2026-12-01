import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Select, Space, Spin, Table } from 'antd'
import { api } from '../api/client'
import type { SalaryProfile } from '../api/salary-profiles'
import { useRoleAccess } from './RoleAccess'

interface Entry {
  version: number; status?: 'confirmed' | 'mismatch'; source_kind: 'system' | 'paper'; agreed_monthly_salary: string;
  profile_monthly_salary: string; amount_matches: boolean; contract_no?: string; archive_no?: string;
  clause_location?: string; verified_at?: string; verified_by_name?: string | null
}
interface Result {
  profile_id: number; root_profile_id: number | null; root_monthly_salary: string | null; root_effective_from: string | null; version: number; can_register: boolean;
  status: 'confirmed' | 'mismatch' | 'unrecorded'; items: Entry[]
}
interface ContractOption { id: number; contract_no: string; start_date: string; end_date: string | null; contract_version: string }
interface Values { source_kind: 'system' | 'paper'; agreed_monthly_salary: string; source?: string; archive_no?: string; clause_location?: string }
const moneyPattern = /^\d{1,12}(?:\.\d{1,2})?$/
function cents(value?: string | null) {
  if (!value || !/^\d{1,12}(?:\.\d{1,2}0*)?$/.test(value)) return null
  const [whole, fraction = ''] = value.split('.')
  return BigInt(whole) * 100n + BigInt((fraction + '00').slice(0, 2))
}

export function SalaryContractBasis({ employee, profile, close, selectRoot }: {
  employee: number; profile: SalaryProfile; close: () => void; selectRoot: (id: number) => void
}) {
  const access = useRoleAccess()
  const endpoint = `/v1/hr/employees/${employee}/salary-profiles/${profile.id}/contract-basis`
  const [data, setData] = useState<Result>()
  const [error, setError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [options, setOptions] = useState<ContractOption[]>()
  const [optionsError, setOptionsError] = useState('')
  const [optionRefresh, setOptionRefresh] = useState(0)
  const [form] = Form.useForm<Values>()
  const kind = Form.useWatch('source_kind', form)
  const amount = Form.useWatch('agreed_monthly_salary', form)
  const stored = cents(data?.root_monthly_salary), entered = cents(amount)
  const matches = stored != null && entered != null ? stored === entered : undefined

  useEffect(() => {
    let active = true
    setData(undefined); setError(''); setEditing(false)
    api.get<Result>(endpoint).then(result => {
      if (result.profile_id !== profile.id || !Array.isArray(result.items) || !Number.isInteger(result.version)) throw new Error('薪资合同依据未读完整，请重新读取。')
      if (active) setData(result)
    }).catch(err => { if (active) setError(err instanceof Error ? err.message : '暂时无法读取合同依据。') })
    return () => { active = false }
  }, [endpoint, profile.id, refresh])
  useEffect(() => {
    let active = true
    setOptions(undefined); setOptionsError('')
    if (!editing || kind !== 'system') return
    api.get<{ items: ContractOption[] }>(endpoint + '/contracts').then(result => {
      if (!Array.isArray(result.items)) throw new Error('合同清单未读完整，请重试。')
      if (active) setOptions(result.items)
    }).catch(err => { if (active) setOptionsError(err instanceof Error ? err.message : '暂时无法读取可选合同。') })
    return () => { active = false }
  }, [endpoint, editing, kind, optionRefresh])
  async function submit(v: Values) {
    if (busy || !data?.can_register || !access.can('salary:write') || matches === undefined) return
    const picked = options?.find(c => String(c.id) + ':' + c.contract_version === v.source)
    if (v.source_kind === 'system' && !picked) { setSaveError('请重新核对并选择这名员工的劳动合同。'); return }
    setBusy(true); setSaveError('')
    try {
      await api.post(endpoint, { expected_version: data.version, source_kind: v.source_kind, agreed_monthly_salary: v.agreed_monthly_salary,
        ...(v.source_kind === 'paper' ? { archive_no: v.archive_no?.trim() } : { contract_id: picked!.id, expected_contract_version: picked!.contract_version }),
        ...(v.clause_location?.trim() ? { clause_location: v.clause_location.trim() } : {}) })
      setEditing(false); setRefresh(n => n + 1)
    } catch (err) { setSaveError(err instanceof Error ? err.message : '暂时未能登记，请重新核对合同。') }
    finally { setBusy(false) }
  }
  return <Modal open title="首份月薪的合同依据" footer={null} onCancel={() => { if (!busy) close() }}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={() => setRefresh(n => n + 1)}>重新读取</Button>} /> :
      !data ? <Spin /> : <Space direction="vertical" style={{ width: '100%' }}>
        <p>当前查看的薪资档案自 {profile.effective_from} 起生效。</p>
        {data.root_effective_from && <p>此处核对首份月薪，原档案自 {data.root_effective_from} 生效，月薪 {data.root_monthly_salary} 元。</p>}
        {data.status === 'unrecorded' && <Alert type="info" message="未登记合同依据" />}
        {data.status === 'mismatch' && <Alert type="warning" message="合同约定与原档案金额不一致，待核对。" description="请按原有工资更正或调整流程办理。" />}
        {data.status === 'confirmed' && <Alert type="success" message="已核对，合同约定月薪与原档案一致。" />}
        {!!data.items.length && <Table rowKey="version" size="small" pagination={{ pageSize: 5 }} dataSource={data.items} columns={[
          { title: '登记次序', dataIndex: 'version' }, { title: '合同依据', render: (_, r) => <>{r.source_kind === 'system' ? '系统合同 ' + r.contract_no : '纸本归档 ' + r.archive_no}{r.clause_location && <> · {r.clause_location}</>}</> },
          { title: '合同约定月薪（元）', dataIndex: 'agreed_monthly_salary' }, { title: '原档案月薪（元）', dataIndex: 'profile_monthly_salary' },
          { title: '登记人', render: (_, r) => r.verified_by_name || '未记录姓名' },
          { title: '核对结果', render: (_, r) => r.amount_matches ? '金额一致' : '金额不一致，待核对' },
        ]} />}
        {!data.can_register && data.root_profile_id && data.root_profile_id !== profile.id && <Button onClick={() => selectRoot(data.root_profile_id!)}>查看首份月薪档案</Button>}
        {data.can_register && access.can('salary:write') && !editing && <Button onClick={() => {
          form.resetFields(); setSaveError(''); setEditing(true)
        }}>{data.version ? '重新登记依据' : '登记合同依据'}</Button>}
        {editing && <Form form={form} layout="vertical" disabled={busy} preserve={false} onFinish={submit}>
          <Form.Item name="source_kind" label="依据来源" rules={[{ required: true, message: '请选择依据来源' }]}><Select options={[
            { value: 'system', label: '系统内的劳动合同' }, { value: 'paper', label: '纸本劳动合同' },
          ]} /></Form.Item>
          {kind === 'system' && <>
            {optionsError && <Alert type="warning" message={optionsError} action={<Button onClick={() => setOptionRefresh(n => n + 1)}>重试合同清单</Button>} />}
            <Form.Item name="source" label="劳动合同" rules={[{ required: true, message: '请选择这名员工的劳动合同' }]}>
              <Select showSearch optionFilterProp="label" loading={!options && !optionsError} disabled={!options} options={options?.map(c => ({
                value: String(c.id) + ':' + c.contract_version, label: c.contract_no + '（' + c.start_date + ' 起）',
              }))} />
            </Form.Item>
          </>}
          {kind === 'paper' && <Form.Item name="archive_no" label="纸本归档编号" rules={[{ required: true, whitespace: true, message: '请填写纸本合同归档编号' }]}><Input /></Form.Item>}
          <Form.Item name="clause_location" label="工资条款位置（选填）"><Input placeholder="例如第 3 页第 5 条" /></Form.Item>
          <Form.Item name="agreed_monthly_salary" label="合同约定月薪（元）" rules={[{ required: true, message: '请填写合同约定月薪' }, { pattern: moneyPattern, message: '请填写有效金额，最多保留两位小数' }]}><Input inputMode="decimal" /></Form.Item>
          {matches !== undefined && <p>{matches ? '合同约定金额与原档案一致。' : '合同约定金额与原档案不一致。登记差异后，请按工资更正或调整流程办理。'}</p>}
          {saveError && <Alert type="warning" message={saveError} action={<Button onClick={() => setRefresh(n => n + 1)}>重读原档案</Button>} />}
          <Button type="primary" htmlType="submit" loading={busy} disabled={matches === undefined}>{matches === false ? '登记差异' : '登记核对结果'}</Button>
        </Form>}
      </Space>}
  </Modal>
}
