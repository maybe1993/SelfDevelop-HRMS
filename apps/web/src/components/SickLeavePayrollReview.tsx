import { useRef, useState } from 'react'
import { Alert, Card, Checkbox, Form, Input, Modal, Select, Space } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import { PAYROLL_REOPEN, type PayrollReopenSickLeaveReview } from '../api/payroll-reopen'
import { sickLeavePayApi, type DurationMode, type SickLeaveDraft, type SickLeaveReviewDay } from '../api/sick-leave-pay'
import { useCurrentPage } from '../utils/use-current-page'
import { useRoleAccess } from './RoleAccess'
import { SICK_LEAVE_ASSESS } from './SickLeavePaySettings'

const durationNames: Record<DurationMode, string> = {
  continuous: '单次连续病假',
  calendar_year: '自然年累计病假',
  none: '不分时长',
}
const money = /^\d{1,12}(\.\d{1,2})?$/
const duration = /^\d{1,6}(\.\d{1,6})?$/
const positive = (value: string | undefined) => value != null && /[1-9]/.test(value)

type ReviewFields = {
  already_paid?: string
  paid_ref?: string
  duration_days?: string
  duration_ref?: string
  item_codes?: string[]
}

const paidRules = [{ required: true, pattern: money, message: '请填写非负金额，精确到分。确未计入时填 0。' }]
const paidReference = [{ required: true, whitespace: true, message: '请填写原工资计入情况的核对依据。' }]
const durationRules = [{ required: true, pattern: duration, message: '请填写核对后的非负天数，最多六位小数。' }]
const durationReference = [{ required: true, whitespace: true, message: '请填写病假时长的核对依据。' }]

export function sickLeaveStatus(value: SickLeaveDraft) {
  if (value.status === 'applied') return '本次明细已采用'
  return value.review?.days.length ? '已有核对记录，请重新试算' : '待核对'
}

function reviewFields(value: SickLeaveDraft): ReviewFields[] {
  const incomeCodes = new Set(value.items.filter(item => item.type === 'income').map(item => item.code))
  return value.days.map(day => {
    const original = value.review?.days.find(row => row.date === day.date
      && row.attendance_ref === day.attendance_ref && row.duration_mode === day.duration_mode)
    return original ? {
      already_paid: original.already_paid,
      paid_ref: original.paid_ref,
      duration_days: original.duration_days ?? undefined,
      duration_ref: original.duration_ref ?? undefined,
      item_codes: original.item_codes.filter(code => incomeCodes.has(code)),
    } : {}
  })
}

type Props = {
  employee: string
  draft: SickLeaveDraft
  close: () => void
} & ({
  mode?: 'ordinary'
  detailId: number
  isDraft: boolean
  saved: () => void
  readAgain: () => void
} | {
  mode: 'reopen'
  confirmReview: (review: PayrollReopenSickLeaveReview) => void
})

export function SickLeavePayrollReview(props: Props) {
  const { employee, draft, close } = props
  const reopen = props.mode === 'reopen'
  const noDays = reopen && draft.days.length === 0
  const readAgain = props.mode === 'reopen' ? close : props.readAgain
  const access = useRoleAccess()
  const alive = useCurrentPage()
  const [form] = Form.useForm<{ days: ReviewFields[] }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [needsRead, setNeedsRead] = useState(false)
  const [confirmedNoDays, setConfirmedNoDays] = useState(false)
  const sending = useRef(false)
  const visible = access.can('payroll:read') && access.canView('payroll:view_amount', 'payroll')
  const mayEdit = visible && access.can(SICK_LEAVE_ASSESS)
    && (props.mode === 'reopen' ? access.can(PAYROLL_REOPEN) && access.can('payroll:calculate') : props.isDraft)
  const ready = draft.can_review !== false && draft.quote_ref.trim() !== '' && (reopen || draft.days.length > 0)
    && draft.days.every(day => day.duration_mode !== null && day.attendance_ref.trim() !== '')
  const income = draft.items.filter(item => item.type === 'income')

  async function submit({ days = [] }: { days: ReviewFields[] }) {
    if (!alive() || !mayEdit || !ready || needsRead || sending.current || (noDays && !confirmedNoDays)) return
    setError('')
    const payload: SickLeaveReviewDay[] = []
    for (const [index, day] of draft.days.entries()) {
      const value = days[index]
      if (!value?.already_paid || !value.paid_ref?.trim() || day.duration_mode === null) return
      const itemCodes = positive(value.already_paid) ? value.item_codes ?? [] : []
      if (positive(value.already_paid) && !itemCodes.length) {
        setError(`${day.date}：已计入金额大于 0 时，请选择对应的原收入项目。`)
        return
      }
      payload.push({
        date: day.date, attendance_ref: day.attendance_ref, duration_mode: day.duration_mode,
        duration_days: day.duration_mode === 'none' ? null : value.duration_days ?? null,
        duration_ref: day.duration_mode === 'none' ? null : value.duration_ref?.trim() ?? null,
        already_paid: value.already_paid, paid_ref: value.paid_ref.trim(),
        item_codes: itemCodes,
      })
    }
    if (props.mode === 'reopen') {
      props.confirmReview({ quote_ref: draft.quote_ref, days: payload, confirm_no_days: noDays && confirmedNoDays })
      return
    }
    sending.current = true
    setBusy(true)
    try {
      await sickLeavePayApi.savePayrollReview(props.detailId, {
        quote_ref: draft.quote_ref, expected_version_id: draft.review?.id ?? null, days: payload,
      })
      if (alive()) props.saved()
    } catch (e) {
      if (!alive()) return
      const unconfirmed = !(e instanceof ApiError) || isWriteResultUnconfirmed(e)
      const stale = e instanceof ApiError && e.code === 'PAYROLL_SICK_LEAVE_REVIEW_CHANGED'
      if (unconfirmed || stale) setNeedsRead(true)
      setError(stale ? '核对依据或记录已有变化。请先重新读取工资明细，再核对本次病假工资。'
        : unconfirmed ? '暂时无法确认核对记录是否已保存。请先重新读取工资明细，确认记录后再处理。'
          : e instanceof Error ? e.message : '请核对本次填写的病假工资资料。')
    } finally {
      sending.current = false
      if (alive()) setBusy(false)
    }
  }

  if (!visible || (reopen && !mayEdit)) return null
  return <Modal title={reopen ? '核对本次病假' : `${employee}的病假工资`} open width={720}
    onCancel={() => { if (!sending.current) (needsRead ? readAgain : close)() }}
    onOk={() => needsRead ? readAgain() : form.submit()}
    okText={needsRead ? '重新读取工资明细' : reopen ? '确认并试算' : '保存病假核对'}
    footer={mayEdit && ready ? undefined : null} confirmLoading={busy}
    okButtonProps={{ disabled: noDays && !confirmedNoDays }}
    cancelButtonProps={{ disabled: busy }} closable={!busy} keyboard={!busy} maskClosable={!busy}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type={draft.status === 'pending' ? 'warning' : 'info'} showIcon message={sickLeaveStatus(draft)}
        description={draft.reason || undefined} />
      {mayEdit && !reopen && <p>地区规则和员工工龄、基数在“薪资档案”中维护。保存核对后请回到算薪页，用原方案、月份和人员重新试算。</p>}
      {mayEdit && reopen && <p>{employee}。请核对本次病假，确认后按这里填写的依据试算新版工资。</p>}
      {draft.result && <p>病假工资应付 {draft.result.target_pay} 元，原工资已计入 {draft.result.already_paid} 元，本次差额 {draft.result.adjustment} 元。</p>}
      {mayEdit && !ready && <Alert type="warning" showIcon message={reopen
        ? '请按上方提示补齐资料，再重新读取本次病假。'
        : '请按上方提示补齐资料，重新试算后再核对病假工资。'} />}
      {error && <Alert type="error" showIcon message={error} />}
      {noDays && ready && <Checkbox checked={confirmedNoDays}
        onChange={event => setConfirmedNoDays(event.target.checked)}>确认原病假本次无须计入</Checkbox>}
      <Form form={form} layout="vertical" initialValues={{ days: reviewFields(draft) }} onFinish={values => void submit(values)}
        disabled={busy || needsRead}>
        {draft.days.map((day, index) => {
          const recorded = draft.review?.days.find(row => row.date === day.date)
          return <Card key={day.date} size="small" title={day.date}>
          <p>排班 {day.scheduled_minutes} 分钟，病假 {day.sick_minutes} 分钟。{day.duration_mode === null
            ? '病假时长口径待核对。' : `时长口径为${durationNames[day.duration_mode]}。`}</p>
          {mayEdit && ready ? <>
            {day.duration_mode !== 'none' && <>
              <Form.Item name={['days', index, 'duration_days']} label={`${day.date} 病假时长（天）`} rules={durationRules}>
                <Input inputMode="decimal" />
              </Form.Item>
              <Form.Item name={['days', index, 'duration_ref']} label={`${day.date} 时长核对依据`} rules={durationReference}>
                <Input.TextArea maxLength={500} />
              </Form.Item>
            </>}
            <Form.Item name={['days', index, 'already_paid']} label={`${day.date} 原工资已计入金额（元）`} rules={paidRules}
              extra="请逐日填写。确未计入病假工资时填 0。">
              <Input inputMode="decimal" />
            </Form.Item>
            <Form.Item name={['days', index, 'paid_ref']} label={`${day.date} 原工资计入情况的依据`} rules={paidReference}>
              <Input.TextArea maxLength={500} />
            </Form.Item>
            <Form.Item name={['days', index, 'item_codes']} label={`${day.date} 原收入项目`}
              extra="已计入金额大于 0 时，选择原工资收入项目作为依据。">
              <Select mode="multiple" options={income.map(item => ({
                value: item.code, label: `${item.name}（${item.code}，${item.amount} 元）`,
              }))} />
            </Form.Item>
          </> : recorded && <>
            <p>原工资已计入 {recorded.already_paid} 元。{recorded.paid_ref}</p>
            {recorded.duration_days !== null && <p>核对时长 {recorded.duration_days} 天。{recorded.duration_ref}</p>}
          </>}
        </Card>})}
      </Form>
    </Space>
  </Modal>
}
