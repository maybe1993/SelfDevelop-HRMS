import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Space, Table } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'
import { useRoleAccess } from './RoleAccess'

type Account = { version_id: number; holder: string; last_four: string }
type HistoryRow = { id: number; created_at: string; operator_name: string; people: number; total_amount: string }
type HistoryPage = { items: HistoryRow[]; next_before: number | null }
const problem = (error: unknown) => error instanceof Error ? error.message : '暂时无法读取，请稍后重试。'

export function BankAccountEditor({ employee }: { employee: number }) {
  const access = useRoleAccess()
  const [open, setOpen] = useState(false)
  const [account, setAccount] = useState<Account | null>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [form] = Form.useForm<{ holder: string; account: string }>()
  const token = useRef(0)
  useEffect(() => () => { token.current++ }, [])
  if (!access.can('payroll:bank_account_manage') || !access.canView('employee:view_bank', 'payroll')) return null
  const path = '/v1/payroll/bank-accounts/' + employee
  async function show() {
    const turn = ++token.current
    setOpen(true); setBusy(true); setAccount(undefined); setError(''); form.resetFields()
    try {
      const data = await api.get<{ account: Account | null }>(path)
      if (turn === token.current) { setAccount(data.account); form.setFieldValue('holder', data.account?.holder ?? '') }
    } catch (e) { if (turn === token.current) setError(problem(e)) }
    finally { if (turn === token.current) setBusy(false) }
  }
  function close() {
    token.current++; form.resetFields(); setAccount(undefined); setOpen(false); setBusy(false)
  }
  async function save(values: { holder: string; account: string }) {
    if (busy || account === undefined) return
    const turn = token.current
    setBusy(true); setError('')
    try {
      await api.put(path, { ...values, expected_version_id: account?.version_id ?? null })
      if (turn === token.current) close()
    } catch (e) { if (turn === token.current) { setError(problem(e)); form.resetFields(['account']); setAccount(undefined) } }
    finally { if (turn === token.current) setBusy(false) }
  }
  return <><Button onClick={show}>工资收款资料</Button>
    <Modal open={open} title="工资收款资料" onCancel={close} onOk={() => form.submit()} okText="保存收款资料"
      okButtonProps={{ disabled: account === undefined }} confirmLoading={busy} forceRender>
      {error && <Alert type="error" message={error} action={<Button onClick={show}>重新读取</Button>} />}
      {account !== undefined && <p>{account ? '当前收款账号尾号为 ' + account.last_four + '。更换时请填写完整的新账号。' : '该员工还没有工资收款资料。'}</p>}
      <Form form={form} layout="vertical" onFinish={save} autoComplete="off" disabled={busy || account === undefined}>
        <Form.Item label="户名" name="holder" rules={[{ required: true, whitespace: true, message: '请填写收款户名' }]}><Input maxLength={120} /></Form.Item>
        <Form.Item label="收款账号" name="account" rules={[{ required: true, pattern: /^[0-9]{6,34}$/, message: '请填写完整的数字收款账号' }]}>
          <Input inputMode="numeric" maxLength={34} autoComplete="off" /></Form.Item>
      </Form>
    </Modal></>
}

type ExportLine = { detail_id: number; employee_no: string; holder: string; last_four: string; net_pay: string; version_id: number }
function ExportLines({ path }: { path: string }) {
  const [after, setAfter] = useState<number | null>(0), [rows,setRows] = useState<ExportLine[]>([])
  const [busy,setBusy] = useState(false), [error,setError] = useState('')
  const token = useRef(0)
  useEffect(() => () => { token.current++ }, [])
  async function load() {
    if (busy || after === null) return
    const turn = ++token.current
    setBusy(true); setError('')
    try {
      const data = await api.get<{items: ExportLine[]; next_after: number | null}>(path + '?after=' + after)
      if (turn === token.current) { setRows(prev => [...prev, ...data.items]); setAfter(data.next_after) }
    } catch (e) { if (turn === token.current) setError(problem(e)) }
    finally { if (turn === token.current) setBusy(false) }
  }
  return <><Table size="small" rowKey="detail_id" dataSource={rows} pagination={false} locale={{emptyText:'点击下方按钮查看明细'}} columns={[
    {title:'工号',dataIndex:'employee_no'}, {title:'户名',dataIndex:'holder'}, {title:'账号尾号',dataIndex:'last_four'},
    {title:'收款资料版本',dataIndex:'version_id'}, {title:'当次实发（元）',dataIndex:'net_pay'},
  ]} />{error && <Alert type="error" message={error} />}
  {after !== null && <Button onClick={load} loading={busy}>{rows.length ? '查看后续明细' : '查看当次收款明细'}</Button>}</>
}

export function BankExportButton({ task }: { task: { id: number; period: string } }) {
  const access = useRoleAccess()
  const [open, setOpen] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [rows, setRows] = useState<HistoryRow[]>([]), [before, setBefore] = useState<number | null>(null)
  const token = useRef(0)
  useEffect(() => () => { token.current++ }, [])
  if (!access.can('payroll:bank_export') || !access.canView('employee:view_bank', 'payroll') || !access.canView('payroll:view_amount', 'payroll')) return null
  const path = '/v1/payroll/tasks/' + task.id + '/bank-exports'
  async function history(older = false) {
    const turn = ++token.current
    setBusy(true); setError('')
    if (!older) { setRows([]); setBefore(null) }
    try {
      const data = await api.get<HistoryPage>(path + (older && before ? '?before=' + before : ''))
      if (turn === token.current) { setRows(prev => older ? [...prev, ...data.items] : data.items); setBefore(data.next_before) }
    } catch (e) { if (turn === token.current) setError(problem(e)) }
    finally { if (turn === token.current) setBusy(false) }
  }
  async function download() {
    if (busy) return
    const turn = ++token.current
    setBusy(true); setError('')
    try {
      const result = await api.postDownload(path)
      if (turn !== token.current) return
      const url = URL.createObjectURL(result.blob)
      const a = document.createElement('a')
      a.href = url; a.download = result.disposition.match(/filename="(bank-payroll-[0-9-]+\.xlsx)"/)?.[1] ?? ('银行代发-' + task.period + '.xlsx')
      document.body.appendChild(a); a.click(); a.remove()
      const release = URL.revokeObjectURL.bind(URL)
      window.setTimeout(() => release(url), 1000)
      await history()
    } catch (e) { if (turn === token.current) setError(problem(e)) }
    finally { if (turn === token.current) setBusy(false) }
  }
  return <><Button size="small" onClick={() => { setOpen(true); void history() }}>银行代发</Button>
    <Modal open={open} title={task.period + ' 银行代发'} width={720} footer={null} onCancel={() => { token.current++; setOpen(false); setBusy(false) }}>
      <p>按当前有效的收款账号导出整批工资。每次导出都会留记录，实际付款请在银行办理。</p>
      <Space><Button type="primary" disabled={busy} onClick={download}>导出代发 Excel</Button><Button disabled={busy} onClick={() => history()}>刷新导出记录</Button></Space>
      {error && <Alert type="error" message={error} showIcon />}
      <Table rowKey="id" size="small" dataSource={rows} loading={busy} pagination={false} expandable={{
        expandedRowRender: row => <ExportLines key={row.id} path={path + '/' + row.id + '/lines'} />,
      }} locale={{ emptyText: '暂无导出记录' }} columns={[
        { title: '导出时间', render: (_, row) => dayjs(row.created_at).format('YYYY-MM-DD HH:mm') },
        { title: '操作人', dataIndex: 'operator_name' }, { title: '人数', dataIndex: 'people' },
        { title: '实发合计（元）', dataIndex: 'total_amount' },
      ]} />
      {before && <Button disabled={busy} onClick={() => history(true)}>查看更早的记录</Button>}
    </Modal></>
}
