import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Input, Modal, Select, Space, Table } from 'antd'
import { hrApi, type PersonnelEffect } from '../api/hr'
import { RoleButton, useRoleAccess } from './RoleAccess'
import { resignationDateText } from './ResignationDateFields'

const statuses: Record<string, string> = {
  pending: '待生效', needs_review: '待 HR 核对', applied: '已生效', cancelled: '已取消',
}

export function PersonnelEffectsPanel({ onApplied }: { onApplied: () => void }) {
  const { message } = App.useApp()
  const access = useRoleAccess()
  const [status, setStatus] = useState('needs_review')
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [rows, setRows] = useState<PersonnelEffect[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [target, setTarget] = useState<PersonnelEffect>()
  const [reason, setReason] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true); setError(''); setRows([]); setTotal(0)
    hrApi.personnelEffects(status, page).then(result => {
      if (!active) return
      if (!Array.isArray(result.items)) throw new Error('暂时无法读取人事安排，请刷新再试。')
      const lastPage = Math.max(1, Math.ceil(result.total / 10))
      if (page > lastPage) setPage(lastPage)
      else { setRows(result.items); setTotal(result.total) }
    }).catch(cause => {
      if (active) setError(cause instanceof Error ? cause.message : '暂时无法读取人事安排。')
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [status, page, refresh])

  async function save(row: PersonnelEffect, cancel: boolean) {
    if (busy || !access.can('employee:write') || (cancel ? !row.can_cancel || !reason.trim() : !row.can_apply)) return
    setBusy(true)
    try {
      if (cancel) await hrApi.cancelPersonnelEffect(row.id, reason.trim())
      else await hrApi.applyPersonnelEffect(row.id)
      setTarget(undefined); setReason('')
      setRefresh(v => v + 1); onApplied()
      message.success(cancel ? '已取消原安排，原审批记录已保留。' : '已完成核对，请查看最新办理结果。')
    } catch (cause) {
      message.error(cause instanceof Error ? cause.message : '暂时未能办理，请刷新核对。')
    } finally { setBusy(false) }
  }

  return <Card title="转正、调动和离职安排" size="small" extra={<Space wrap>
    <Select aria-label="人事安排状态" value={status} onChange={v => { setPage(1); setStatus(v) }}
      options={[{ value: '', label: '全部状态' }, ...Object.entries(statuses).map(([value, label]) => ({ value, label }))]} />
    <Button onClick={() => setRefresh(v => v + 1)}>刷新安排</Button>
  </Space>}>
    {error ? <Alert type="warning" showIcon message={error} /> : <>
      {status === 'needs_review' && total > 0 && <Alert type="warning" showIcon
        message={`有 ${total} 项人事安排需要核对，员工档案保留原内容。`} />}
      <Table size="small" rowKey="id" loading={loading} dataSource={rows}
        locale={{ emptyText: status === 'needs_review' ? '暂无需要核对的人事安排' : '暂无符合条件的安排' }}
        pagination={{ current: page, pageSize: 10, total, showSizeChanger: false, onChange: setPage }}
        columns={[
          { title: '员工', dataIndex: 'employee_name' },
          { title: '安排', render: (_, r) => r.business_type === 'regular' ? '转正' : r.business_type === 'transfer' ? '调动' : '离职' },
          { title: '生效日期', render: (_, r) => r.business_type === 'resign' ? '—' : r.effective_date },
          { title: '最后工作日期', render: (_, r) => r.business_type === 'resign' ? resignationDateText(r.last_work_date) : '—' },
          { title: '最后计薪日期', render: (_, r) => r.business_type === 'resign' ? resignationDateText(r.last_pay_date) : '—' },
          { title: '调入安排', render: (_, r) => r.business_type === 'transfer'
            ? [r.target_department_name, r.target_position_name].filter(Boolean).join(' · ') || '保留原安排' : '—' },
          { title: '状态', render: (_, r) => statuses[r.status] ?? '需核对' },
          { title: '办理说明', render: (_, r) => r.cancellation_reason || r.message || '—' },
          ...(access.can('employee:write') ? [{ title: '操作', render: (_: unknown, r: PersonnelEffect) => <Space>
            {r.can_apply && <RoleButton disabled={busy} onClick={() => void save(r, false)}>办理生效</RoleButton>}
            {r.can_cancel && <RoleButton disabled={busy} onClick={() => { setReason(''); setTarget(r) }}>取消安排</RoleButton>}
          </Space> }] : []),
        ]} />
    </>}
    <Modal open={!!target} title={`取消${target?.employee_name ?? ''}的人事安排？`}
      okText="确认取消安排" cancelText="保留安排" confirmLoading={busy} okButtonProps={{ disabled: !reason.trim() }}
      onCancel={() => { if (!busy) setTarget(undefined) }} onOk={() => { if (target) void save(target, true) }}>
      <p>原审批记录会保留。{target?.business_type === 'resign' ? '更改最后工作日期或最后计薪日期，需要重新提交审批。' : '更改生效日期、调入部门或岗位，需要重新提交审批。'}</p>
      <Input.TextArea aria-label="取消原因" placeholder="填写取消原因" maxLength={1000} value={reason} onChange={e => setReason(e.target.value)} />
    </Modal>
  </Card>
}
