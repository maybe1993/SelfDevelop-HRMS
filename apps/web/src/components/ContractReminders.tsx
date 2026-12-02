import { useEffect, useState } from 'react'
import { Alert, App, Button, Checkbox, InputNumber, Modal, Space, Table } from 'antd'
import { api } from '../api/client'
import { useRoleAccess } from './RoleAccess'

const endpoint = '/v1/hr/contract-reminders'
const receive = 'employee:contract_alert_receive'
const manage = 'employee:contract_alert_manage'
interface Options { enabled: boolean; advance_days: number }
interface Reminder { contract_id: number; contract_no: string; employee_name: string; sent_on: string; end_date: string; read: boolean }

export function ContractReminders() {
  const { can, isAssigned } = useRoleAccess()
  const { message } = App.useApp()
  const [view, setView] = useState<'settings' | 'inbox' | null>(null)
  const [options, setOptions] = useState<Options | null>(null)
  const [days, setDays] = useState<number | null>(null)
  const [rows, setRows] = useState<Reminder[]>([])
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  useEffect(() => {
    if (!view) return
    let current = true
    setError(''); setBusy(true); setOptions(null); setRows([]); setTotal(0)
    async function load() {
      if (view === 'settings') {
        const value = await api.get<Options>(endpoint + '/settings')
        if (current) { setOptions(value); setDays(value.advance_days) }
      } else {
        const value = await api.get<{ total: number; items: Reminder[] }>(endpoint + '?page=' + page)
        if (current) { setRows(value.items); setTotal(value.total) }
      }
    }
    load().catch(e => { if (current) setError(e instanceof Error ? e.message : '读取失败，请重试') })
      .finally(() => { if (current) setBusy(false) })
    return () => { current = false }
  }, [view, page, reload])

  async function save() {
    if (!options || !days || !can(manage)) return
    setBusy(true)
    try {
      await api.put(endpoint + '/settings', { enabled: options.enabled, advance_days: days })
      setView(null); message.success('合同到期提醒设置已保存')
    } catch (e) { message.error(e instanceof Error ? e.message : '未能保存设置') }
    finally { setBusy(false) }
  }
  async function markRead(row: Reminder) {
    if (!isAssigned(receive)) return
    try {
      await api.post(endpoint + '/' + row.contract_id + '/read')
      setRows(items => items.map(item => item.contract_id === row.contract_id ? { ...item, read: true } : item))
    } catch (e) { message.error(e instanceof Error ? e.message : '未能标记已读'); setReload(i => i + 1) }
  }
  return <Space wrap>
    {isAssigned(receive) && <Button onClick={() => { setPage(1); setView('inbox') }}>我的合同到期提醒</Button>}
    {can(manage) && <Button onClick={() => setView('settings')}>设置到期提醒</Button>}
    <Modal open={view === 'settings' && can(manage)} title="设置合同到期提醒" okText="保存设置" cancelText="取消"
      confirmLoading={busy} okButtonProps={{ disabled: !options || !days || !Number.isInteger(days) || days < 1 || days > 180 }}
      onOk={save} onCancel={() => setView(null)}>
      {error && <Alert type="error" message={error} />}
      {options && <Space direction="vertical">
        <Checkbox checked={options.enabled} onChange={e => setOptions({ ...options, enabled: e.target.checked })}>启用合同到期提醒</Checkbox>
        <label>提前天数 <InputNumber aria-label="提前天数" min={1} max={180} precision={0} value={days} onChange={setDays} /> 天</label>
        <span>系统按北京时间每天检查。合同进入提醒期时，负责该员工且有收件权限的 HR 会收到一次站内提醒。</span>
      </Space>}
    </Modal>
    <Modal open={view === 'inbox' && isAssigned(receive)} title="我的合同到期提醒" width={780} footer={null} onCancel={() => setView(null)}>
      {error ? <Alert type="error" message={error} action={<Button onClick={() => setReload(i => i + 1)}>重试</Button>} /> :
        <Table<Reminder> loading={busy} rowKey="contract_id" dataSource={rows} size="small"
          locale={{ emptyText: '暂无合同到期提醒' }} pagination={{ current: page, total, pageSize: 20, showSizeChanger: false, onChange: setPage }}
          columns={[
            { title: '员工', dataIndex: 'employee_name' }, { title: '合同编号', dataIndex: 'contract_no' },
            { title: '发出提醒时的到期日', dataIndex: 'end_date' }, { title: '提醒日期', dataIndex: 'sent_on' },
            { title: '收件状态', render: (_, row) => row.read ? '已读' : <Button size="small" onClick={() => markRead(row)}>标记已读</Button> },
          ]} />}
    </Modal>
  </Space>
}
