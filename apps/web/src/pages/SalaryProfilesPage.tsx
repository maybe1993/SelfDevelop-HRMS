import { BankAccountEditor } from '../components/PayrollBank'
import { SalaryContractBasis } from '../components/SalaryContractBasis'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, DatePicker, Form, InputNumber, Select, Space, Table, Tag } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { api, ApiError, type CurrentUser } from '../api/client'
import { loadSalaryHistory, salaryProfileError, type SalaryProfile } from '../api/salary-profiles'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleAccess } from '../components/RoleAccess'
import { ErrorState, PageHeader } from '../components/States'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { useCurrentPage } from '../utils/use-current-page'
import AnnualPaymentPlans from '../components/AnnualPaymentPlans'
import AnnualBalanceReview from '../components/AnnualBalanceReview'
import AnnualRecoveryReview from '../components/AnnualRecoveryReview'
import AnnualNativeSources from '../components/AnnualNativeSources'
import AnnualOpeningReviews from '../components/AnnualOpeningReviews'
import LegacyPayrollDocumentLinks from '../components/LegacyPayrollDocumentLinks'

interface Values { effective_from: Dayjs; monthly_salary?: string | null; annual_salary?: string | null; annual_payout_mode: string; monthly_payout_ratio: string }
const modes: Record<string, string> = { monthly: '年薪全额按月发放', bimonthly: '年薪按比例月发，余额另行发放', quarterly: '年薪按自选月份集中发放' }
export default function SalaryProfilesPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} read="payroll:read" permission="salary:write" writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write', 'payroll:adjust'] }}>
    <SalaryProfilesContent />
  </RoleAccessProvider>
}
function SalaryProfilesContent() {
  const access = useRoleAccess(), isCurrentPage = useCurrentPage(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const [people, setPeople] = useState<StaffOption[]>([]), [peopleLoading, setPeopleLoading] = useState(true), [peopleError, setPeopleError] = useState<unknown>(null)
  const [employee, setEmployee] = useState<number>(), [rows, setRows] = useState<SalaryProfile[]>([])
  const [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null), [reload, setReload] = useState(0)
  const [open, setOpen] = useState(false), [preparing, setPreparing] = useState(false), [busy, setBusy] = useState(false)
  const [token, setToken] = useState(''), [formError, setFormError] = useState<unknown>(null), [form] = Form.useForm<Values>()
  const serial = useRef(0), [peopleReload, setPeopleReload] = useState(0)
  const [basisProfile, setBasisProfile] = useState<SalaryProfile>()
  const [annualOpen, setAnnualOpen] = useState(false)
  const [balanceOpen, setBalanceOpen] = useState(false)
  const [recoveryOpen, setRecoveryOpen] = useState(false)
  const [nativeOpen, setNativeOpen] = useState(false)
  const [reviewsOpen, setReviewsOpen] = useState(false)
  const [documentLinksOpen, setDocumentLinksOpen] = useState(false)
  useEffect(() => {
    let current = true
    setPeople([]); setPeopleLoading(true); setPeopleError(null); setEmployee(undefined); setBasisProfile(undefined)
    loadStaffOptions('salary-profiles').then(value => { if (current) setPeople(value) }, () => {
      if (current) setPeopleError(salaryProfileError('人员名单未读完整，请重试。'))
    }).finally(() => { if (current) setPeopleLoading(false) })
    return () => { current = false }
  }, [peopleReload])
  useEffect(() => {
    let current = true
    serial.current++; setOpen(false); setPreparing(false); setToken(''); form.resetFields(); setRows([]); setError(null); setLoading(!!employee)
    if (employee) loadSalaryHistory(employee).then(result => { if (current) setRows(result.items) }, e => { if (current) setError(e) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false; serial.current++ }
  }, [employee, reload, form])
  function close() { serial.current++; setOpen(false); setPreparing(false); setToken(''); setFormError(null); form.resetFields() }
  async function start(copyId?: number) {
    if (!access.can() || !employee || peopleLoading || peopleError) return
    const request = ++serial.current
    setOpen(true); setPreparing(true); setToken(''); setFormError(null); form.resetFields()
    try {
      const result = await loadSalaryHistory(employee)
      if (!isCurrentPage() || request !== serial.current) return
      const original = copyId === undefined ? undefined : result.items.find(row => row.id === copyId)
      if (copyId !== undefined && !original) throw salaryProfileError('原档案已变化，请关闭后重新核对。')
      if (original && [original.monthly_salary, original.annual_salary, original.monthly_payout_ratio, original.annual_payout_mode].includes('***'))
        throw salaryProfileError('当前不能完整查看工资内容，请联系管理员核对显示权限。')
      setRows(result.items); setToken(result.configuration_token)
      form.setFieldsValue({ effective_from: dayjs(), monthly_salary: original?.monthly_salary, annual_salary: original?.annual_salary,
        annual_payout_mode: original?.annual_payout_mode ?? 'monthly', monthly_payout_ratio: original?.monthly_payout_ratio ?? '1' })
    } catch (e) { if (isCurrentPage() && request === serial.current) setFormError(e) }
    finally { if (isCurrentPage() && request === serial.current) setPreparing(false) }
  }
  async function save() {
    if (!access.can() || !employee || !token || preparing || busy) return
    const request = serial.current, selected = employee
    let values: Values
    try { values = await form.validateFields() } catch { return }
    if (!isCurrentPage() || request !== serial.current) return
    if (values.monthly_salary == null && values.annual_salary == null) { setFormError(salaryProfileError('月薪、年薪至少填写一项，金额为0时请明确填0。')); return }
    setBusy(true); setFormError(null)
    try {
      await api.put(`/v1/hr/employees/${selected}/salary-profile`, { ...values, effective_from: values.effective_from.format('YYYY-MM-DD'),
        monthly_salary: values.monthly_salary ?? null, annual_salary: values.annual_salary ?? null, expected_configuration_token: token })
      if (isCurrentPage() && request === serial.current) { message.success('薪资档案已另存，原记录和已锁定工资保持不变。需要更新工资草稿时，请重新试算。'); close(); setReload(n => n + 1) }
    } catch (e) { if (isCurrentPage() && request === serial.current) { setToken(''); setFormError(e) } }
    finally { if (isCurrentPage()) setBusy(false) }
  }
  const money = (value: string | null) => !visible ? '***' : value === null ? '未填写' : value
  return <Space direction="vertical" style={{ width: '100%' }} size="middle">
    <PageHeader title="薪资档案" description="按员工保存带生效日期的工资设置，旧档案保留。这里只修改工资依据，不会自动改动已锁定的工资。" />
    {!visible && <Alert type="info" showIcon message="当前角色可以查看档案日期和状态，工资金额及计算方式已隐藏。修改前需由管理员开通完整的工资内容显示权限。" />}
    {peopleError ? <ErrorState error={peopleError} onRetry={() => setPeopleReload(n => n + 1)} /> : <Card>
      <Space wrap><Select aria-label="选择员工" showSearch optionFilterProp="label" placeholder="请选择员工" style={{ minWidth: 260 }} loading={peopleLoading}
        disabled={peopleLoading || busy || preparing} value={employee} onChange={id => { setBasisProfile(undefined); setEmployee(id) }} options={people.map(p => ({ value: p.id, label: `${p.name}（${p.employee_no}）` }))} />
        <Button disabled={!employee || loading || busy || preparing} onClick={() => setReload(n => n + 1)}>重新读取</Button>
        {employee && <BankAccountEditor key={employee} employee={employee} />}
        <Button disabled={!employee || loading || busy || preparing} onClick={() => setAnnualOpen(n => !n)}>年度发放计划</Button>
        {visible && <Button disabled={!employee || loading || busy || preparing} onClick={() => setNativeOpen(n => !n)}>查看原工资</Button>}
        {visible && <Button disabled={!employee || loading || busy || preparing} onClick={() => setReviewsOpen(n => !n)}>逐月来源核对</Button>}
        {visible && access.can('payroll:document_read') && <Button disabled={!employee || loading || busy || preparing} onClick={() => setDocumentLinksOpen(n => !n)}>逐月原件位置</Button>}
        <Button disabled={!employee || loading || busy || preparing} onClick={() => setBalanceOpen(n => !n)}>核定离职待扣款</Button>
        <Button disabled={!employee || loading || busy || preparing} onClick={() => setRecoveryOpen(n => !n)}>年度多发款记录</Button>
        <RoleButton type="primary" disabled={!employee || loading || !!error || busy || preparing} onClick={() => void start()}>新增薪资档案</RoleButton>
      </Space>
      {error ? <ErrorState error={error} onRetry={() => setReload(n => n + 1)} /> : <Table rowKey="id" loading={loading} dataSource={rows} pagination={{ pageSize: 20 }}
        locale={{ emptyText: employee ? '该员工还没有薪资档案' : '请先选择员工' }} scroll={{ x: 950 }} columns={[
          { title: '生效日期', dataIndex: 'effective_from' }, { title: '月薪（元）', render: (_, r) => money(r.monthly_salary) },
          { title: '年薪（元）', render: (_, r) => money(r.annual_salary) },
          { title: '年薪发放方式', render: (_, r) => visible ? modes[r.annual_payout_mode] ?? '待核对' : '***' },
          { title: '年薪月发比例', render: (_, r) => !visible || r.monthly_payout_ratio === '***' ? '***' : `${Number(r.monthly_payout_ratio) * 100}%` },
          { title: '状态', render: (_, r) => <Tag>{r.status === 'active' ? '有效档案' : '待核对'}</Tag> },
          { title: '操作', render: (_, r) => <Space wrap>
            {visible && r.monthly_salary != null && <Button type="link" onClick={() => setBasisProfile(r)}>月薪合同依据</Button>}
            <RoleButton disabled={busy || preparing || loading} onClick={() => void start(r.id)}>复制为新档案</RoleButton>
          </Space> },
        ]} />}
    </Card>}
    {employee && visible && basisProfile?.employee_id === employee && <SalaryContractBasis key={basisProfile.id} employee={employee} profile={basisProfile}
      close={() => setBasisProfile(undefined)} selectRoot={id => {
        const original = rows.find(r => r.id === id)
        if (original) setBasisProfile(original)
        else { setBasisProfile(undefined); message.info('首份档案已变化，请重新选择员工后核对。'); setReload(n => n + 1) }
      }} />}
    {annualOpen && employee && <AnnualPaymentPlans key={employee} employee={employee} />}
    {nativeOpen && visible && employee && <AnnualNativeSources key={employee} employee={employee} />}
    {reviewsOpen && visible && employee && <AnnualOpeningReviews key={employee} employee={employee} />}
    {documentLinksOpen && visible && access.can('payroll:document_read') && employee && <LegacyPayrollDocumentLinks key={employee} employee={employee} />}
    {balanceOpen && employee && <AnnualBalanceReview key={employee} employee={employee} />}
    {recoveryOpen && employee && <AnnualRecoveryReview key={employee} employee={employee} />}
    <RoleModal title="另存薪资档案" open={open} confirmLoading={busy} onCancel={close} onOk={() => void save()} okText="另存新档案"
      cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} okButtonProps={{ disabled: preparing || !token || busy }} destroyOnClose>
      <Alert type="info" showIcon message="保存会新增一份档案。工资试算按生效日期选择适用档案；月薪大于0时优先采用月薪，否则按年薪设置折算。已锁定工资不会被覆盖。" />
      <Alert style={{ marginTop: 12 }} type="warning" showIcon message="年薪余额和集中款须另配年度发放计划。计划、历史已发款或待扣款未核对时，试算会提示先补齐。" />
      {preparing ? <p>正在重新读取原档案，请稍候…</p> : <Form form={form} layout="vertical" style={{ marginTop: 16 }} preserve={false}>
        <Form.Item name="effective_from" label="生效日期" rules={[{ required: true, message: '请选择生效日期' }]}><DatePicker style={{ width: '100%' }} /></Form.Item>
        <Form.Item name="monthly_salary" label="月薪（元）"><InputNumber<string> stringMode min="0" precision={2} style={{ width: '100%' }} /></Form.Item>
        <Form.Item name="annual_salary" label="年薪（元）"><InputNumber<string> stringMode min="0" precision={2} style={{ width: '100%' }} /></Form.Item>
        <Form.Item name="annual_payout_mode" label="年薪发放方式" rules={[{ required: true }]}><Select options={Object.entries(modes).map(([value, label]) => ({ value, label }))} /></Form.Item>
        <Form.Item name="monthly_payout_ratio" label="年薪按比例月发的比例" extra="只在按比例月发时采用。1表示100%，0表示当月不发年薪，余额须另有发放月份。" rules={[{ required: true, message: '请填写0到1之间的比例' }]}>
          <InputNumber<string> stringMode min="0" max="1" step="0.01" style={{ width: '100%' }} />
        </Form.Item>
      </Form>}
      {!!formError && <Alert type="error" showIcon message="薪资档案尚未保存"
        description={formError instanceof ApiError ? formError.message : '请关闭本窗口后重新打开，再核对并保存；仍未完成时请联系管理员。'} />}
    </RoleModal>
  </Space>
}
