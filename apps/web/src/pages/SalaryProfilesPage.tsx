import { BankAccountEditor } from '../components/PayrollBank'
import { SalaryContractBasis } from '../components/SalaryContractBasis'
import { SalaryProfileEditor, salaryPayoutModes } from '../components/SalaryProfileEditor'
import { useEffect, useState } from 'react'
import { Alert, App, Button, Card, Select, Space, Table, Tag } from 'antd'
import type { CurrentUser } from '../api/client'
import { loadSalaryHistory, salaryProfileError, type SalaryProfile } from '../api/salary-profiles'
import { RoleAccessProvider, RoleButton, useRoleAccess } from '../components/RoleAccess'
import { ErrorState, PageHeader } from '../components/States'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import AnnualPaymentPlans from '../components/AnnualPaymentPlans'
import AnnualBalanceReview from '../components/AnnualBalanceReview'
import AnnualRecoveryReview from '../components/AnnualRecoveryReview'
import AnnualNativeSources from '../components/AnnualNativeSources'
import AnnualOpeningReviews from '../components/AnnualOpeningReviews'
import LegacyPayrollDocumentLinks from '../components/LegacyPayrollDocumentLinks'
import { SickLeaveEmployeeAssessment, SickLeaveRegionSettings, SICK_LEAVE_ASSESS, SICK_LEAVE_RULE_MANAGE } from '../components/SickLeavePaySettings'

export default function SalaryProfilesPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} read="payroll:read" permission="salary:write" writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write', 'payroll:adjust'] }}>
    <SalaryProfilesContent companyScope={user?.is_super === true || user?.data_scope_unrestricted === true} />
  </RoleAccessProvider>
}
function SalaryProfilesContent({ companyScope }: { companyScope: boolean }) {
  const access = useRoleAccess(), { message } = App.useApp()
  const visible = access.canView('payroll:view_amount', 'payroll')
  const canManageSickLeaveRules = companyScope && access.can(SICK_LEAVE_RULE_MANAGE)
  const canAssessSickLeave = visible && access.can(SICK_LEAVE_ASSESS)
  const [people, setPeople] = useState<StaffOption[]>([]), [peopleLoading, setPeopleLoading] = useState(true), [peopleError, setPeopleError] = useState<unknown>(null)
  const [employee, setEmployee] = useState<number>(), [rows, setRows] = useState<SalaryProfile[]>([])
  const [loading, setLoading] = useState(false), [error, setError] = useState<unknown>(null), [reload, setReload] = useState(0)
  const [editor, setEditor] = useState<{ copyId?: number }>()
  const [peopleReload, setPeopleReload] = useState(0)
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
    setEditor(undefined); setRows([]); setError(null); setLoading(!!employee)
    if (employee) loadSalaryHistory(employee).then(result => { if (current) setRows(result.items) }, e => { if (current) setError(e) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [employee, reload])
  const money = (value: string | null) => !visible ? '***' : value === null ? '未填写' : value
  return <Space direction="vertical" style={{ width: '100%' }} size="middle">
    <PageHeader title="薪资档案" description="按员工保存带生效日期的工资设置，旧档案保留。这里只修改工资依据，不会自动改动已锁定的工资。" />
    {canManageSickLeaveRules && <SickLeaveRegionSettings />}
    {visible && access.can('salary:write') && <Alert type="info" showIcon message="员工返聘后，请用返聘日作为生效日期，新增薪资档案。沿用原标准时，可选“复制为新档案”后保存。年薪有集中发放安排的，还需重新保存年度发放计划。" />}
    {!visible && <Alert type="info" showIcon message="当前角色可以查看档案日期和状态，工资金额及计算方式已隐藏。修改前需由管理员开通完整的工资内容显示权限。" />}
    {peopleError ? <ErrorState error={peopleError} onRetry={() => setPeopleReload(n => n + 1)} /> : <Card>
      <Space wrap><Select aria-label="选择员工" showSearch optionFilterProp="label" placeholder="请选择员工" style={{ minWidth: 260 }} loading={peopleLoading}
        disabled={peopleLoading || !!editor} value={employee} onChange={id => { setBasisProfile(undefined); setEmployee(id) }} options={people.map(p => ({ value: p.id, label: `${p.name}（${p.employee_no}）` }))} />
        <Button disabled={!employee || loading || !!editor} onClick={() => setReload(n => n + 1)}>重新读取</Button>
        {employee && <BankAccountEditor key={employee} employee={employee} />}
        <Button disabled={!employee || loading || !!editor} onClick={() => setAnnualOpen(n => !n)}>年度发放计划</Button>
        {visible && <Button disabled={!employee || loading || !!editor} onClick={() => setNativeOpen(n => !n)}>查看原工资</Button>}
        {visible && <Button disabled={!employee || loading || !!editor} onClick={() => setReviewsOpen(n => !n)}>逐月来源核对</Button>}
        {visible && access.can('payroll:document_read') && <Button disabled={!employee || loading || !!editor} onClick={() => setDocumentLinksOpen(n => !n)}>逐月原件位置</Button>}
        <Button disabled={!employee || loading || !!editor} onClick={() => setBalanceOpen(n => !n)}>核定离职待扣款</Button>
        <Button disabled={!employee || loading || !!editor} onClick={() => setRecoveryOpen(n => !n)}>年度多发款记录</Button>
        <RoleButton type="primary" disabled={!employee || loading || !!error || !!editor} onClick={() => setEditor({})}>新增薪资档案</RoleButton>
      </Space>
      {error ? <ErrorState error={error} onRetry={() => setReload(n => n + 1)} /> : <Table rowKey="id" loading={loading} dataSource={rows} pagination={{ pageSize: 20 }}
        locale={{ emptyText: employee ? '该员工还没有薪资档案' : '请先选择员工' }} scroll={{ x: 950 }} columns={[
          { title: '生效日期', dataIndex: 'effective_from' }, { title: '月薪（元）', render: (_, r) => money(r.monthly_salary) },
          { title: '年薪（元）', render: (_, r) => money(r.annual_salary) },
          { title: '年薪发放方式', render: (_, r) => visible ? salaryPayoutModes[r.annual_payout_mode] ?? '待核对' : '***' },
          { title: '年薪月发比例', render: (_, r) => !visible || r.monthly_payout_ratio === '***' ? '***' : `${Number(r.monthly_payout_ratio) * 100}%` },
          { title: '状态', render: (_, r) => <Tag>{r.status === 'active' ? '有效档案' : '待核对'}</Tag> },
          { title: '操作', render: (_, r) => <Space wrap>
            {visible && r.monthly_salary != null && <Button type="link" onClick={() => setBasisProfile(r)}>月薪合同依据</Button>}
            <RoleButton disabled={!!editor || loading} onClick={() => setEditor({ copyId: r.id })}>复制为新档案</RoleButton>
          </Space> },
        ]} />}
    </Card>}
    {employee && canAssessSickLeave && <SickLeaveEmployeeAssessment key={employee} employee={employee} />}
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
    {employee && editor && <SalaryProfileEditor key={employee} employeeId={employee} copyId={editor.copyId} onLoaded={setRows}
      onClose={() => setEditor(undefined)} onSaved={() => setReload(n => n + 1)} />}
  </Space>
}
