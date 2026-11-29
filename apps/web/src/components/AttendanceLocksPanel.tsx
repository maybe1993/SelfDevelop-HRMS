import { AttendanceWriteButton, AttendanceWriteModal, useAttendanceAccess } from './AttendanceAccess'
import { withCompanyAttendanceScope } from './CompanyAttendanceScope'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Checkbox, Form, Input, Select, Space, Table, Tag } from 'antd'
import { api } from '../api/client'
import { ErrorState } from './States'

type LockRow = {
  id: number; name: string; start_date: string; end_date: string; employee_ids: number[]
  state: string; event_id: number; reason: string; closing_confirmed?: boolean
  history: { id: number; action: string; actor_id: number; reason: string; at: string; closing_confirmed?: boolean }[]
}
type ReviewDay = { employee_id: number; employee_no: string; employee_name: string; date: string;
  actual_minutes: number | null; deducted_leave_minutes: number | null; pending_makeup_minutes: number | null;
  projected_absent_minutes: number | null; issues: string[] }
type Review = { complete: boolean; preview_token: string | null; total: number; page: number; page_size: number;
  total_projected_absent_minutes: number | null; rows: ReviewDay[] }
const base = '/v1/attendance/settings/period-locks'

function AttendanceLocksPanelContent({ employees }: { employees: { id: number; name: string }[] }) {
  const [rows, setRows] = useState<LockRow[]>([])
  const [error, setError] = useState<unknown>(null)
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [unlocking, setUnlocking] = useState<LockRow | null>(null)
  const [reason, setReason] = useState('')
  const [finalReview, setFinalReview] = useState(false)
  const [review, setReview] = useState<Review | null>(null)
  const [reviewBusy, setReviewBusy] = useState(false)
  const active = useRef(true)
  const loadNumber = useRef(0)
  const reviewNumber = useRef(0)
  const access = useAttendanceAccess()
  const [form] = Form.useForm()
  const { message } = App.useApp()
  const load = async () => {
    const number = ++loadNumber.current
    try { const result = await api.get<LockRow[]>(base); if (active.current && number === loadNumber.current) { setRows(result); setError(null) } }
    catch (e) { if (active.current && number === loadNumber.current) setError(e) }
  }
  useEffect(() => { active.current = true; void load(); return () => { active.current = false; ++loadNumber.current; ++reviewNumber.current } }, [])
  const clearReview = () => { ++reviewNumber.current; setReview(null); setReviewBusy(false) }
  const closeForm = () => { clearReview(); setOpen(false); setFinalReview(false); form.resetFields() }
  const check = async (page = 1) => {
    let values
    try { values = await form.validateFields(['employee_ids', 'start_date', 'end_date']) } catch { return }
    if (!active.current || !access.can('companyCalculate')) return
    const number = ++reviewNumber.current
    setReviewBusy(true)
    try {
      const result = await api.post<Review>(`${base}/preview`, { ...values, page, page_size: 50 })
      if (active.current && number === reviewNumber.current) setReview(result)
    } catch (e) {
      if (active.current && number === reviewNumber.current) { setReview(null); message.error(e instanceof Error ? e.message : '核对失败，请刷新后重试') }
    } finally { if (active.current && number === reviewNumber.current) setReviewBusy(false) }
  }
  const save = async () => {
    let values
    try { values = await form.validateFields() } catch { return }
    if (!active.current || !access.can(finalReview ? 'companyCalculate' : 'companyWrite')) return
    if (finalReview && (!review?.complete || !review.preview_token || reviewBusy)) { message.error('请先核对本次全部员工和日期，补齐问题后再确认锁定'); return }
    setSaving(true)
    try {
      await api.post(base, { ...values, ...(finalReview ? { preview_token: review!.preview_token } : {}) })
      if (!active.current) return
      closeForm(); await load()
      if (active.current) message.success('已锁定选定员工和日期，原考勤记录已保留')
    } catch (e) { if (active.current) { clearReview(); message.error(e instanceof Error ? e.message : '锁定失败，请核对') } }
    finally { if (active.current) setSaving(false) }
  }
  const unlock = async () => {
    if (!unlocking || !reason.trim()) { message.error('请填写解锁原因'); return }
    setSaving(true)
    try {
      await api.post(`${base}/${unlocking.id}/unlock`, { expected_event_id: unlocking.event_id, reason })
      if (!active.current) return
      setUnlocking(null); await load(); if (active.current) message.success('已解锁，操作记录已保留；未锁定的工资请重新试算，已锁定的工资请使用调整单')
    } catch (e) { if (active.current) message.error(e instanceof Error ? e.message : '解锁失败，请核对') }
    finally { if (active.current) setSaving(false) }
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Alert type="info" showIcon message="锁定具体考勤期间"
      description="可选择一位或多位员工及日期。批量重算时，所选期间内有锁定记录的员工会整人跳过，保留全部原考勤结果，其他员工照常计算。锁定期间仍禁止排班、打卡导入、请假加班补卡的生效或撤销及月报刷新。跨夜按已启用归属方案核对。解锁须填写原因；员工名单按锁定时保存。" />
    {error ? <ErrorState error={error} onRetry={() => void load()} /> : null}
    <AttendanceWriteButton operation="companyWrite" type="primary" onClick={() => setOpen(true)}>锁定具体期间</AttendanceWriteButton>
    <Table<LockRow> rowKey="id" dataSource={rows} size="small" columns={[
      { title: '名称', dataIndex: 'name' },
      { title: '日期', render: (_, r) => `${r.start_date} 至 ${r.end_date}` },
      { title: '员工', render: (_, r) => r.employee_ids.map(id => employees.find(e => e.id === id)?.name ?? `员工编号${id}`).join('、') },
      { title: '状态', render: (_, r) => <Tag color={r.state === 'locked' ? 'red' : 'green'}>{r.state === 'locked' ? r.closing_confirmed ? '已锁定，已核定缺卡' : '已锁定，保留现有结果' : '已解锁'}</Tag> },
      { title: '操作', render: (_, r) => r.state === 'locked' ? <AttendanceWriteButton operation="companyWrite" onClick={() => { setReason(''); setUnlocking(r) }}>解锁</AttendanceWriteButton> : null },
    ]} expandable={{ expandedRowRender: r => <Space direction="vertical">{r.history.map(e =>
      <span key={e.id}>{e.action === 'locked' ? e.closing_confirmed ? '锁定并核定缺卡' : '锁定' : '解锁'} · {e.at} · 经办账号 #{e.actor_id} · {e.reason}</span>)}</Space> }} />
    <AttendanceWriteModal operation="companyWrite" title="锁定具体考勤期间" open={open} onCancel={closeForm} onOk={() => void save()}
      width={980} confirmLoading={saving} okText="确认锁定" cancelText="返回" closable={!saving} maskClosable={!saving}
      cancelButtonProps={{ disabled: saving }} okButtonProps={{ disabled: reviewBusy || (finalReview && !review?.complete) }}>
      <Form form={form} layout="vertical" disabled={saving || reviewBusy} onValuesChange={clearReview}>
        <Form.Item name="name" label="名称" rules={[{ required: true, whitespace: true }]}><Input maxLength={64} /></Form.Item>
        <Form.Item name="employee_ids" label="员工" rules={[{ required: true }]}>
          <Select mode="multiple" optionFilterProp="label" options={employees.map(e => ({ value: e.id, label: e.name }))} />
        </Form.Item>
        <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]}><Input type="date" /></Form.Item>
        <Form.Item name="reason" label="锁定原因" rules={[{ required: true, whitespace: true }]}><Input.TextArea maxLength={300} /></Form.Item>
      </Form>
      {access.can('companyCalculate') && <Checkbox disabled={saving || reviewBusy} checked={finalReview} onChange={e => { clearReview(); setFinalReview(e.target.checked) }}>同时核定未补齐的缺卡时间</Checkbox>}
      {finalReview && <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
        <Alert type="warning" showIcon message="先核对，再确认锁定"
          description="只核定仍无出勤依据的排班时间。已批准请假、公出和已启用豁免先扣除，重叠不重复计算。确认后保存核定结果，工资仍须按工资方案重新试算。人工调整或依据不齐时先核对原记录；取消勾选可仅锁定保留现有结果。" />
        <AttendanceWriteButton operation="companyCalculate" loading={reviewBusy} disabled={saving} onClick={() => void check()}>核对缺卡结果</AttendanceWriteButton>
        {review && <>
          <Alert type={review.complete ? 'info' : 'warning'} showIcon message={review.complete
            ? `已核对全部${review.total}条考勤，预计核定旷工${review.total_projected_absent_minutes}分钟；尚未保存`
            : '本次还有待核对的问题，不能确认核定；现有结果保留'} />
          <Table<ReviewDay> size="small" rowKey={r => `${r.employee_id}:${r.date}`} dataSource={review.rows} loading={reviewBusy}
            pagination={{ current: review.page, pageSize: review.page_size, total: review.total, showSizeChanger: false, onChange: page => void check(page) }} columns={[
              { title: '员工', render: (_, r) => `${r.employee_no} ${r.employee_name}` }, { title: '日期', dataIndex: 'date' },
              { title: '已计出勤(分钟)', dataIndex: 'actual_minutes', render: v => v ?? '待核对' },
              { title: '仍扣出勤的请假(分钟)', dataIndex: 'deducted_leave_minutes', render: v => v ?? '待核对' },
              { title: '待补卡(分钟)', dataIndex: 'pending_makeup_minutes', render: v => v ?? '待核对' },
              { title: '拟核定旷工(分钟)', dataIndex: 'projected_absent_minutes', render: v => v ?? '待核对' },
              { title: '核对情况', render: (_, r) => r.issues.length ? r.issues.join('；') : '可核对' },
            ]} />
        </>}
      </Space>}
    </AttendanceWriteModal>
    <AttendanceWriteModal operation="companyWrite" title="解锁考勤期间" open={!!unlocking} onCancel={() => setUnlocking(null)}
      onOk={() => void unlock()} confirmLoading={saving} okText="确认解锁" cancelText="返回">
      <p>{unlocking?.name} · {unlocking?.start_date} 至 {unlocking?.end_date}</p>
      <Input.TextArea aria-label="解锁原因" placeholder="请填写解锁原因" value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
    </AttendanceWriteModal>
  </Space>
}

export const AttendanceLocksPanel = withCompanyAttendanceScope(AttendanceLocksPanelContent)
