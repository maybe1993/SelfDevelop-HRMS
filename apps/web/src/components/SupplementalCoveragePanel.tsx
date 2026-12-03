import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Form, Input, Select, Space, Table } from 'antd'
import { supplementalCoverageApi, type SupplementalCoverage } from '../api/insurance'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { newRequestId } from '../utils/request-id'
import { useRoleAccess } from './RoleAccess'

type Values = Pick<SupplementalCoverage, 'insurer' | 'kind' | 'start_date' | 'end_date'>

function CoverageRegister({ employeeId }: { employeeId: number }) {
  const access = useRoleAccess()
  const [page, setPage] = useState(1)
  const [version, setVersion] = useState(0)
  const [list, setList] = useState<{ items: SupplementalCoverage[]; total: number }>()
  const [readError, setReadError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [notice, setNotice] = useState('')
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const attempt = useRef('')
  const pending = useRef(false)
  useEffect(() => {
    let active = true
    setReadError(''); setList(undefined)
    void supplementalCoverageApi.list(employeeId, page).then(value => {
      if (active) setList(value)
    }).catch((error: Error) => { if (active) setReadError(error.message) })
    return () => { active = false }
  }, [employeeId, page, version])

  async function save(value: Values) {
    if (!access.can() || pending.current) return
    pending.current = true
    setSaving(true); setSaveError(''); setNotice('')
    try {
      await supplementalCoverageApi.save({ ...value, kind: value.kind.trim(), insurer: value.insurer.trim(),
        employee_id: employeeId, request_id: attempt.current })
      setEditing(false); setNotice('保障已登记。'); setPage(1); setVersion(n => n + 1)
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : '暂时无法确认登记结果，请刷新并核对。')
    } finally {
      pending.current = false; setSaving(false)
    }
  }

  return <Space direction="vertical" style={{ width: '100%' }}>
    {readError && <Alert type="error" message={readError}
      action={<Button onClick={() => setVersion(n => n + 1)}>重新读取</Button>} />}
    {notice && <Alert type="success" message={notice} />}
    <Table rowKey="id" size="small" loading={!list && !readError} dataSource={list?.items || []}
      locale={{ emptyText: '暂无商业保险保障记录' }}
      pagination={{ current: page, total: list?.total || 0, pageSize: 20, showSizeChanger: false, onChange: setPage }}
      columns={[{ title: '险种', dataIndex: 'kind' }, { title: '保险公司', dataIndex: 'insurer' },
        { title: '保障开始日期', dataIndex: 'start_date' }, { title: '保障结束日期', dataIndex: 'end_date' }]} />
    {access.can() && !editing && <Button onClick={() => {
      attempt.current = newRequestId(); setSaveError(''); setNotice(''); setEditing(true)
    }}>登记保障</Button>}
    {access.can() && editing && <Form<Values> layout="vertical" disabled={saving} onFinish={save}
      onValuesChange={() => { attempt.current = newRequestId() }}>
      <Form.Item name="kind" label="险种" rules={[{ required: true, whitespace: true, message: '请填写险种。' }]}>
        <Input maxLength={100} placeholder="例如：团体意外险" />
      </Form.Item>
      <Form.Item name="insurer" label="保险公司" rules={[{ required: true, whitespace: true, message: '请填写保险公司。' }]}>
        <Input maxLength={150} />
      </Form.Item>
      <Form.Item name="start_date" label="保障开始日期" rules={[{ required: true, message: '请选择开始日期。' }]}>
        <Input type="date" />
      </Form.Item>
      <Form.Item name="end_date" label="保障结束日期" dependencies={['start_date']} rules={[
        { required: true, message: '请选择结束日期。' },
        ({ getFieldValue }) => ({ validator: (_, end) => end && getFieldValue('start_date') > end
          ? Promise.reject(new Error('结束日期不能早于开始日期。')) : Promise.resolve() }),
      ]}><Input type="date" /></Form.Item>
      {saveError && <Alert type="error" message={saveError} />}
      <Space><Button type="primary" loading={saving} htmlType="submit">保存保障记录</Button>
        <Button disabled={saving} onClick={() => setEditing(false)}>取消</Button></Space>
    </Form>}
  </Space>
}

export function SupplementalCoveragePanel() {
  const [employees, setEmployees] = useState<StaffOption[]>()
  const [selected, setSelected] = useState<number>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let active = true
    setError('')
    void loadStaffOptions('insurance-coverage').then(rows => { if (active) setEmployees(rows) })
      .catch((cause: Error) => { if (active) setError(cause.message) })
    return () => { active = false }
  }, [retry])
  return <Card title="商业保险" style={{ marginBottom: 16 }}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <span>按员工登记保障。员工自付保费由薪资专员按工资方案另行处理。</span>
      {error && <Alert type="error" message={error} action={<Button onClick={() => setRetry(n => n + 1)}>重新读取员工</Button>} />}
      <Select aria-label="选择保障员工" showSearch optionFilterProp="label" placeholder="选择员工查看保障"
        style={{ width: '100%', maxWidth: 360 }} loading={!employees && !error} value={selected} onChange={setSelected}
        options={employees?.map(e => ({ value: e.id, label: e.name + '（' + e.employee_no + '）' }))} />
      {selected !== undefined && <CoverageRegister key={selected} employeeId={selected} />}
    </Space>
  </Card>
}
