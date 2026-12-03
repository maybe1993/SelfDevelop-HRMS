import { useEffect, useState } from 'react'
import { Alert, App, DatePicker, Form, InputNumber, Select } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { api, ApiError } from '../api/client'
import { loadSalaryHistory, salaryProfileError, type SalaryProfile } from '../api/salary-profiles'
import { RoleModal, useRoleAccess } from './RoleAccess'
import { useCurrentPage } from '../utils/use-current-page'

interface Values {
  effective_from: Dayjs
  monthly_salary?: string | null
  annual_salary?: string | null
  annual_payout_mode: string
  monthly_payout_ratio: string
}

export const salaryPayoutModes: Record<string, string> = {
  monthly: '年薪全额按月发放',
  bimonthly: '年薪按比例月发，余额另行发放',
  quarterly: '年薪按自选月份集中发放',
}

export function SalaryProfileEditor({ employeeId, copyId, employeeLabel, onLoaded, onClose, onSaved }: {
  employeeId: number
  copyId?: number
  employeeLabel?: string
  onLoaded?: (rows: SalaryProfile[]) => void
  onClose: () => void
  onSaved?: () => void
}) {
  const access = useRoleAccess()
  const canEdit = access.can('payroll:read') && access.can('salary:write') && access.canView('payroll:view_amount', 'payroll')
  const isCurrentPage = useCurrentPage()
  const { message } = App.useApp()
  const [form] = Form.useForm<Values>()
  const [preparing, setPreparing] = useState(true)
  const [busy, setBusy] = useState(false)
  const [token, setToken] = useState('')
  const [formError, setFormError] = useState<unknown>(null)

  useEffect(() => {
    if (!canEdit) return
    let current = true
    loadSalaryHistory(employeeId).then(result => {
      if (!current) return
      const original = copyId === undefined ? undefined : result.items.find(row => row.id === copyId)
      if (copyId !== undefined && !original) throw salaryProfileError('原档案已变化，请关闭后重新核对。')
      const masked = result.items.some(row =>
        [row.monthly_salary, row.annual_salary, row.monthly_payout_ratio, row.annual_payout_mode].includes('***'))
      if (masked) {
        throw salaryProfileError('当前不能完整查看工资内容，请联系管理员核对显示权限。')
      }
      onLoaded?.(result.items)
      setToken(result.configuration_token)
      form.setFieldsValue({ effective_from: dayjs(), monthly_salary: original?.monthly_salary, annual_salary: original?.annual_salary,
        annual_payout_mode: original?.annual_payout_mode ?? 'monthly', monthly_payout_ratio: original?.monthly_payout_ratio ?? '1' })
    }).catch(error => { if (current) setFormError(error) })
      .finally(() => { if (current) setPreparing(false) })
    return () => { current = false }
  }, [canEdit, employeeId, copyId, onLoaded, form])

  async function save() {
    if (!canEdit || !token || preparing || busy) return
    let values: Values
    try { values = await form.validateFields() } catch { return }
    if (!isCurrentPage()) return
    if (values.monthly_salary == null && values.annual_salary == null) {
      setFormError(salaryProfileError('月薪、年薪至少填写一项，金额为0时请明确填0。'))
      return
    }
    setBusy(true)
    setFormError(null)
    try {
      await api.put('/v1/hr/employees/' + employeeId + '/salary-profile', {
        ...values, effective_from: values.effective_from.format('YYYY-MM-DD'),
        monthly_salary: values.monthly_salary ?? null, annual_salary: values.annual_salary ?? null,
        expected_configuration_token: token,
      })
      if (!isCurrentPage()) return
      message.success('薪资档案已另存，原记录和已锁定工资保持不变。需要更新工资草稿时，请重新试算。')
      onSaved?.()
      onClose()
    } catch (error) {
      if (isCurrentPage()) { setToken(''); setFormError(error) }
    } finally {
      if (isCurrentPage()) setBusy(false)
    }
  }

  if (!canEdit) return null
  return <RoleModal title={employeeLabel ? '调整薪资 · ' + employeeLabel : '另存薪资档案'} permission="salary:write"
    open confirmLoading={busy} onCancel={onClose} onOk={() => void save()} okText="另存新档案"
    cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} okButtonProps={{ disabled: preparing || !token || busy }} destroyOnClose>
    <Alert type="info" showIcon message="保存会新增一份档案。工资试算按生效日期选择适用档案；月薪大于0时优先采用月薪，否则按年薪设置折算。已锁定工资不会被覆盖。" />
    <Alert style={{ marginTop: 12 }} type="warning" showIcon message="年薪余额和集中款须另配年度发放计划。计划、历史已发款或待扣款未核对时，试算会提示先补齐。" />
    {preparing ? <p>正在重新读取原档案，请稍候…</p> : <Form form={form} layout="vertical" style={{ marginTop: 16 }} preserve={false}>
      <Form.Item name="effective_from" label="生效日期" rules={[{ required: true, message: '请选择生效日期' }]}><DatePicker style={{ width: '100%' }} /></Form.Item>
      <Form.Item name="monthly_salary" label="月薪（元）"><InputNumber<string> stringMode min="0" precision={2} style={{ width: '100%' }} /></Form.Item>
      <Form.Item name="annual_salary" label="年薪（元）"><InputNumber<string> stringMode min="0" precision={2} style={{ width: '100%' }} /></Form.Item>
      <Form.Item name="annual_payout_mode" label="年薪发放方式" rules={[{ required: true }]}><Select options={Object.entries(salaryPayoutModes).map(([value, label]) => ({ value, label }))} /></Form.Item>
      <Form.Item name="monthly_payout_ratio" label="年薪按比例月发的比例" extra="只在按比例月发时采用。1表示100%，0表示当月不发年薪，余额须另有发放月份。" rules={[{ required: true, message: '请填写0到1之间的比例' }]}>
        <InputNumber<string> stringMode min="0" max="1" step="0.01" style={{ width: '100%' }} />
      </Form.Item>
    </Form>}
    {!!formError && <Alert type="error" showIcon message="薪资档案尚未保存"
      description={formError instanceof ApiError ? formError.message : '请关闭本窗口后重新打开，再核对并保存；仍未完成时请联系管理员。'} />}
  </RoleModal>
}
