import { PersonnelEffectsPanel } from '../components/PersonnelEffectsPanel'
import { PersonnelAttachments } from '../components/PersonnelAttachments'
import { SalaryProfileEditor } from '../components/SalaryProfileEditor'
import { directResignationNote, resignationDateNote, resignationDateText } from '../components/ResignationDateFields'
import { useCurrentPage } from '../utils/use-current-page'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess } from '../components/RoleAccess'
/**
 * 人事花名册页（增强版）。
 *
 * 与 EmployeesPage 的区别：这里返回**派生字段**（司龄、合同剩余天数），
 * HR 最常查的这些信息不用自己算。
 *
 * 易用性要点：
 * - 合同到期用颜色分级 + 「还剩 N 天」，紧急程度直观
 * - 按状态只显示**合法**的操作按钮，减少提交后才被拒的挫败
 * - 离职是高风险操作，必须二次确认并要求填原因
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, App, Card, DatePicker, Descriptions, Drawer, Form, Input, Select, Space, Spin, Table, Tag, Tooltip, Typography,
} from 'antd'
import {
  ExclamationCircleOutlined, ReloadOutlined, UserAddOutlined,
  EyeOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import {
  ACTION_META, STATUS_META, availableActions, contractUrgency, hrApi,
  type EmployeeDetail, type ExpiringContract, type LifecycleAction, type RosterItem,
} from '../api/hr'
import { isWriteResultUnconfirmed, orgApi, type CurrentUser } from '../api/client'
import {
  ErrorState, LoadingSkeleton, NoResultEmpty, PageHeader, confirmDanger,
} from '../components/States'

const { Text } = Typography

const GENDER_LABEL: Record<string, string> = { male: '男', female: '女', other: '其他' }
const CONTRACT_TYPE_LABEL: Record<string, string> = {
  fixed_term: '固定期限', open_ended: '无固定期限',
}

function defaultHireDate() {
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date())
  return dayjs(['year', 'month', 'day'].map(type => parts.find(part => part.type === type)?.value).join('-'))
}

/* ---------------- 员工详情抽屉 ---------------- */

function EmployeeDetailDrawer({
  employeeId, identityVisible, onClose, onSaved,
}: { employeeId: number | null; identityVisible: boolean; onClose: () => void; onSaved: () => void }) {
  const access = useRoleAccess()
  const canContact = access.canView('employee:view_contact', 'personnel')
  const canOther = access.canView('employee:view_other_sensitive', 'personnel')
  const canDates = access.canView('employee:view_dates', 'personnel')
  const hasAttachmentPermission = access.can('employee:personnel_attachment_read')
  const canSeeAttachments = hasAttachmentPermission && canContact && canOther && canDates && identityVisible
  const canUploadAttachment = access.can('employee:write') && access.can('employee:personnel_attachment_upload')
  const canAdjustSalary = access.can('payroll:read') && access.can('salary:write') &&
    access.canView('payroll:view_amount', 'payroll')
  const alive = useRef(true), sequence = useRef(0)
  useEffect(() => { alive.current = true; return () => { alive.current = false; sequence.current++ } }, [])
  const [detail, setDetail] = useState<EmployeeDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [editing, setEditing] = useState(false)
  const [salaryEmployeeId, setSalaryEmployeeId] = useState<number | null>(null)
  const [form] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async (id: number) => {
    const key = ++sequence.current
    setLoading(true)
    setDetail(null)
    setEditing(false)
    setSalaryEmployeeId(null)
    try {
      const d = await hrApi.employeeDetail(id)
      if (alive.current && key === sequence.current) setDetail(d)
    } catch (e) {
      if (alive.current && key === sequence.current) toast.error(e instanceof Error ? e.message : '加载失败')
    } finally {
      if (alive.current && key === sequence.current) setLoading(false)
    }
  }, [toast])

  useEffect(() => {
    if (employeeId != null) void load(employeeId)
    else { setDetail(null); setEditing(false); setSalaryEmployeeId(null); form.resetFields() }
    return () => { sequence.current++ }
  }, [employeeId, load, form])

  const startEdit = () => {
    if (!detail) return
    form.resetFields()
    form.setFieldsValue({
      gender: detail.profile.gender,
      ...(canContact ? {
        phone: detail.profile.phone,
        email: detail.profile.email,
        emergency_contact: detail.profile.emergency_contact,
        emergency_phone: detail.profile.emergency_phone,
        address: detail.profile.address,
      } : {}),
      ...(canOther ? { remark: detail.profile.remark } : {}),
    })
    setEditing(true)
  }

  const submitProfile = async () => {
    if (!detail || !access.can()) return
    const key = sequence.current
    try {
      const v = await form.validateFields()
      if (!alive.current || key !== sequence.current) return
      const res = await hrApi.upsertProfile(detail.id, {
        gender: v.gender || null,
        ...(canContact ? {
          phone: v.phone || null,
          email: v.email || null,
          emergency_contact: v.emergency_contact || null,
          emergency_phone: v.emergency_phone || null,
          address: v.address || null,
        } : {}),
        ...(canOther ? { remark: v.remark || null } : {}),
      })
      if (!alive.current || key !== sequence.current) return
      toast.success(res.message)
      setEditing(false)
      await load(detail.id)
      if (alive.current) onSaved()
    } catch (e) {
      if (alive.current && key === sequence.current && e instanceof Error) toast.error(e.message)
    }
  }

  return (
    <Drawer
      title={detail ? `${detail.name}（${detail.employee_no}）` : '员工详情'}
      open={employeeId != null}
      onClose={onClose}
      width={640}
      destroyOnClose
      extra={
        detail && !editing ? (
          <Space>
            {canAdjustSalary && <RoleButton permission="salary:write" onClick={() => setSalaryEmployeeId(detail.id)}>调整薪资</RoleButton>}
            <RoleButton type="primary" onClick={startEdit}>编辑档案</RoleButton>
          </Space>
        ) : detail ? (
          <Space>
            <RoleButton onClick={() => setEditing(false)}>取消</RoleButton>
            <RoleButton type="primary" onClick={() => void submitProfile()}>保存</RoleButton>
          </Space>
        ) : null
      }
    >
      {loading ? (
        <div style={{ textAlign: 'center', padding: 48 }}><Spin /></div>
      ) : !detail ? null : editing ? (
        <Form form={form} layout="vertical">
          {(!canContact || !canOther) && <Alert type="info" showIcon message="不能完整查看的内容已保留，不会随本次保存改动。需要修改时，请联系管理员调整角色设置。" />}
          <Form.Item name="gender" label="性别">
            <Select allowClear options={[
              { value: 'male', label: '男' }, { value: 'female', label: '女' },
              { value: 'other', label: '其他' },
            ]} />
          </Form.Item>
          {canContact && <><Form.Item name="phone" label="手机号"><Input /></Form.Item>
          <Form.Item name="email" label="邮箱"><Input /></Form.Item>
          <Form.Item name="emergency_contact" label="紧急联系人"><Input /></Form.Item>
          <Form.Item name="emergency_phone" label="紧急联系电话"><Input /></Form.Item>
          <Form.Item name="address" label="住址"><Input.TextArea rows={2} /></Form.Item></>}
          {canOther && <Form.Item name="remark" label="备注"><Input.TextArea rows={2} /></Form.Item>}
        </Form>
      ) : (
        <Space direction="vertical" size={24} style={{ width: '100%' }}>
          <Descriptions title="基本信息" column={2} size="small" bordered>
            <Descriptions.Item label="状态">
              <Tag color={STATUS_META[detail.status]?.color}>
                {STATUS_META[detail.status]?.text ?? detail.status}
              </Tag>
            </Descriptions.Item>
            <Descriptions.Item label="司龄">{detail.tenure?.text ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="部门">{detail.department_name ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="岗位">{detail.position_name ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="入职日期">{detail.hire_date ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="最后工作日期">{!canDates ? '已隐藏' : detail.leave_date || detail.status === 'left' ? resignationDateText(detail.leave_date) : '—'}</Descriptions.Item>
            <Descriptions.Item label="最后计薪日期">{!canDates ? '已隐藏' : detail.last_pay_date || detail.status === 'left' ? resignationDateText(detail.last_pay_date) : '—'}</Descriptions.Item>
            <Descriptions.Item label="证件号">{detail.profile.id_card_masked ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="性别">
              {detail.profile.gender ? GENDER_LABEL[detail.profile.gender] ?? detail.profile.gender : '—'}
            </Descriptions.Item>
            <Descriptions.Item label="手机号">{detail.profile.phone ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="邮箱">{detail.profile.email ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="紧急联系人">
              {detail.profile.emergency_contact
                ? `${detail.profile.emergency_contact} ${detail.profile.emergency_phone ?? ''}` : '—'}
            </Descriptions.Item>
          </Descriptions>

          {canSeeAttachments && <PersonnelAttachments key={detail.id} employeeId={detail.id}
            allowUpload={canUploadAttachment} />}
          {hasAttachmentPermission && !canSeeAttachments &&
            <Text type="secondary">查看人事档案附件需能完整查看员工的证件、联系方式、个人日期及其他敏感资料。</Text>}

          <Descriptions title="合同" column={1} size="small" bordered>
            {detail.contracts.length === 0 && (
              <Descriptions.Item label="暂无合同">—</Descriptions.Item>
            )}
            {detail.contracts.map((c) => (
              <Descriptions.Item key={c.id} label={c.contract_no}>
                <Space>
                  <Tag>{CONTRACT_TYPE_LABEL[c.contract_type] ?? c.contract_type}</Tag>
                  <Text>{c.start_date} ~ {c.end_date ?? '无固定期限'}</Text>
                  {c.terminated && <Tag color="red">已解除</Tag>}
                  {!c.terminated && c.days_left !== null && (
                    <Tag color={contractUrgency(c.days_left).color}>
                      {contractUrgency(c.days_left).text}
                    </Tag>
                  )}
                </Space>
              </Descriptions.Item>
            ))}
          </Descriptions>

          <Descriptions title="人事变动记录" column={1} size="small" bordered>
            {detail.lifecycle.length === 0 && (
              <Descriptions.Item label="暂无记录">—</Descriptions.Item>
            )}
            {detail.lifecycle.map((ev, i) => {
              const departure = ev.action === 'schedule_resign' || ev.action === 'resign'
              const actionText = ev.action === 'schedule_resign' ? '已登记离职安排' : ACTION_META[ev.action as LifecycleAction]?.text ?? '其他人事变动'
              return <Descriptions.Item key={i} label={departure ? actionText : ev.effective_date}>
                <Space wrap>
                  {departure ? <>
                    <Text>最后工作日期：{canDates ? resignationDateText(ev.effective_date) : '已隐藏'}</Text>
                    <Text>最后计薪日期：{canDates ? resignationDateText(ev.last_pay_date) : '已隐藏'}</Text>
                  </> : <Tag>{actionText}</Tag>}
                  <Text>办理后状态：{STATUS_META[ev.status_after]?.text ?? '待 HR 核对'}</Text>
                  {ev.reason && <Text type="secondary">{ev.reason}</Text>}
                </Space>
              </Descriptions.Item>
            })}
          </Descriptions>
        </Space>
      )}
      {canAdjustSalary && detail && detail.id === salaryEmployeeId &&
        <SalaryProfileEditor key={detail.id} employeeId={detail.id} employeeLabel={detail.name + '（' + detail.employee_no + '）'}
          onClose={() => setSalaryEmployeeId(null)} />}
    </Drawer>
  )
}

/* ---------------- 花名册页 ---------------- */

export default function HrRosterPage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="employee:write" read="employee:read"
    writeField={{ code: 'payroll:view_amount', context: 'payroll', permissions: ['salary:write'] }}>
    <HrRosterContent identityVisible={user?.field_visibility?.['employee:view_identity']?.personnel === 'visible'} />
  </RoleAccessProvider>
}

function HrRosterContent({ identityVisible }: { identityVisible: boolean }) {
  const isCurrentPage = useCurrentPage()
  const access = useRoleAccess()
  const canDates = access.canView('employee:view_dates', 'personnel')
  const canContact = access.canView('employee:view_contact', 'personnel')
  const confirmations = useRoleConfirm()
  const [rows, setRows] = useState<RosterItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [exporting, setExporting] = useState(false)
  const latestLoad = useRef(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [keyword, setKeyword] = useState('')
  const [searchText, setSearchText] = useState('')
  const [status, setStatus] = useState<string | undefined>()
  const [departmentId, setDepartmentId] = useState<number | undefined>()
  const [departments, setDepartments] = useState<{ id: number; name: string }[]>([])
  const [positions, setPositions] = useState<{ id: number; name: string }[]>([])

  const [expiring, setExpiring] = useState<ExpiringContract[]>([])
  const [lifecycleTarget, setLifecycleTarget] = useState<
    { row: RosterItem; action: LifecycleAction } | null
  >(null)
  const [lifecycleResult, setLifecycleResult] = useState<{ message: string; status: string }>()
  const [hireModal, setHireModal] = useState(false)
  const [hireBusy, setHireBusy] = useState(false)
  const hireSaving = useRef(false)
  const [detailId, setDetailId] = useState<number | null>(null)
  const [lifeForm] = Form.useForm()
  const [hireForm] = Form.useForm()
  const { message } = App.useApp()

  const load = useCallback(async () => {
    const request = ++latestLoad.current
    setLoading(true)
    setError(null)
    try {
      const [data, exp] = await Promise.all([
        hrApi.roster({
          keyword, status, department_id: departmentId, page, page_size: 20,
        }),
        hrApi.expiringContracts(30).catch(() => [] as ExpiringContract[]),
      ])
      if (request !== latestLoad.current || !isCurrentPage()) return
      if (page > 1 && !data.items.length) { setPage(Math.max(1, Math.ceil(data.total / 20))); return }
      setRows(data.items)
      setTotal(data.total)
      setExpiring(exp)
    } catch (e) {
      if (request === latestLoad.current && isCurrentPage()) setError(e)
    } finally {
      if (request === latestLoad.current && isCurrentPage()) setLoading(false)
    }
  }, [keyword, status, departmentId, page, isCurrentPage])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    orgApi.listDepartments()
      .then((d) => setDepartments(d.map((x) => ({ id: x.id, name: x.name }))))
      .catch(() => undefined)
    hrApi.listPositions()
      .then((p) => setPositions(p.map((x) => ({ id: x.id, name: x.name }))))
      .catch(() => undefined)
  }, [])

  const exportRoster = async () => {
    setExporting(true)
    try {
      if (searchText !== keyword) {
        setKeyword(searchText)
        setPage(1)
      }
      const { blob } = await hrApi.exportRoster({ keyword: searchText, status, department_id: departmentId })
      if (!isCurrentPage()) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = '人事花名册.xlsx'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 2500)
    } catch (error) {
      if (isCurrentPage()) message.error(error instanceof Error ? error.message : '花名册暂时未能导出，请重试。')
    } finally {
      if (isCurrentPage()) setExporting(false)
    }
  }

  const submitLifecycle = async (values: {
    effective_date: Dayjs
    last_pay_date?: Dayjs
    department_id?: number
    position_id?: number
    reason?: string
  }) => {
    if (!isCurrentPage()) return
    if (!lifecycleTarget || !canDates) return
    try {
      const res = await hrApi.lifecycle(lifecycleTarget.row.id, {
        action: lifecycleTarget.action,
        effective_date: values.effective_date.format('YYYY-MM-DD'),
        ...(lifecycleTarget.action === 'resign' ? { last_pay_date: values.last_pay_date?.format('YYYY-MM-DD') } : {}),
        department_id: values.department_id ?? null,
        position_id: values.position_id ?? null,
        reason: values.reason ?? null,
      })
      message.success(res.message)
      if (lifecycleTarget.action === 'resign') setLifecycleResult({ message: res.message, status: res.status_after })
      setLifecycleTarget(null)
      lifeForm.resetFields()
      await load()
    } catch (e) {
      // 后端返回的是可读原因（如"在职状态下不能执行转正"），直接展示
      message.error(e instanceof Error ? e.message : '操作失败')
    }
  }

  const openLifecycle = (row: RosterItem, action: LifecycleAction) => {
    setLifecycleResult(undefined)
    const meta = ACTION_META[action]
    if (meta.danger) {
      confirmations.confirm({
        ...confirmDanger({
          title: `确认办理${meta.text}？`,
          content: action === 'resign' ? resignationDateNote : `该操作会变更「${row.name}」的在职状态，且不可撤销。如为误操作请联系管理员恢复。`,
          okText: `确认${meta.text}`,
        }),
        onOk: () => {
          setLifecycleTarget({ row, action })
          lifeForm.resetFields()
        },
      })
      return
    }
    setLifecycleTarget({ row, action })
    lifeForm.resetFields()
  }

  const submitHire = async (values: {
    employee_no?: string
    name: string
    hire_date: Dayjs
    department_id?: number
    position_id?: number
    phone?: string
  }) => {
    if (!isCurrentPage() || !canDates || hireSaving.current) return
    hireSaving.current = true
    setHireBusy(true)
    try {
      const hired = await hrApi.createEmployee({
        ...(values.employee_no ? { employee_no: values.employee_no } : {}),
        name: values.name,
        hire_date: values.hire_date.format('YYYY-MM-DD'),
        department_id: values.department_id ?? null,
        position_id: values.position_id ?? null,
        ...(canContact ? { phone: values.phone ?? null } : {}),
      })
      if (!isCurrentPage()) return
      message.success(`员工已入职，工号 ${hired.employee_no}，状态为试用期`)
      setHireModal(false)
      hireForm.resetFields()
      await load()
    } catch (e) {
      if (isCurrentPage()) {
        message.error(e instanceof Error && e.message.trim() && !isWriteResultUnconfirmed(e) ? e.message
          : '暂时无法确认入职档案是否已保存。请先在花名册核对该员工的档案，确认未保存后再试。')
      }
    } finally {
      hireSaving.current = false
      if (isCurrentPage()) setHireBusy(false)
    }
  }

  const urgentCount = useMemo(
    () => expiring.filter((c) => (c.days_left ?? 999) <= 7).length,
    [expiring],
  )

  const resetFilters = () => {
    setPage(1)
    setSearchText('')
    setKeyword('')
    setStatus(undefined)
    setDepartmentId(undefined)
  }

  // 只描述"用了什么条件筛选"，文案由 NoResultEmpty 统一包装，
  // 避免出现「未找到匹配「未找到匹配…」的结果」的双层前缀。
  const activeFilterLabel = useMemo(() => {
    const parts: string[] = []
    if (keyword) parts.push(keyword)
    if (status) parts.push(STATUS_META[status]?.text ?? status)
    if (departmentId) {
      const name = departments.find((d) => d.id === departmentId)?.name
      if (name) parts.push(name)
    }
    return parts.join(' · ')
  }, [keyword, status, departmentId, departments])

  const columns: ColumnsType<RosterItem> = [
    { title: '工号', dataIndex: 'employee_no', width: 110, fixed: 'left' },
    { title: '姓名', dataIndex: 'name', width: 100 },
    {
      title: '部门',
      dataIndex: 'department_name',
      width: 120,
      render: (v: string | null) => v ?? <Text type="secondary">—</Text>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 90,
      render: (v: string) => {
        const m = STATUS_META[v] ?? { text: v, color: 'default' }
        return <Tag color={m.color}>{m.text}</Tag>
      },
    },
    {
      title: '岗位',
      dataIndex: 'position_name',
      width: 130,
      render: (v: string | null) => v ?? <Text type="secondary">—</Text>,
    },
    {
      title: '手机号',
      dataIndex: 'phone',
      width: 130,
      render: (v: string | null) => v ?? <Text type="secondary">—</Text>,
    },
    {
      title: '入职日期',
      dataIndex: 'hire_date',
      width: 110,
      render: (v: string | null) => v ?? '—',
    },
    {
      title: '司龄',
      dataIndex: 'tenure',
      width: 130,
      render: (v: RosterItem['tenure']) =>
        v ? <Tooltip title={`共 ${v.days} 天`}>{v.text}</Tooltip> : '—',
    },
    { title: '最后工作日期', render: (_, r) => !canDates ? '已隐藏' : r.leave_date || r.status === 'left' ? resignationDateText(r.leave_date) : '—' },
    { title: '最后计薪日期', render: (_, r) => !canDates ? '已隐藏' : r.last_pay_date || r.status === 'left' ? resignationDateText(r.last_pay_date) : '—' },
    {
      title: '合同',
      render: (_, r: RosterItem) => {
        if (!r.contract) return <Text type="secondary">无合同</Text>
        const u = contractUrgency(r.contract.days_left)
        return (
          <Tooltip title={`合同编号 ${r.contract.contract_no}`}>
            <Tag color={u.color}>{u.text}</Tag>
          </Tooltip>
        )
      },
    },
    {
      title: '操作',
      width: 220,
      fixed: 'right',
      render: (_, r: RosterItem) => {
        const actions = availableActions(r.status)
        return (
          <Space size={0} wrap>
            <RoleButton permission="employee:read"
              size="small" type="link" icon={<EyeOutlined />}
              onClick={() => setDetailId(r.id)}
            >
              详情
            </RoleButton>
            {canDates && actions.map((a) => (
              <RoleButton
                key={a}
                size="small"
                type="link"
                danger={ACTION_META[a].danger}
                onClick={() => openLifecycle(r, a)}
              >
                {ACTION_META[a].text}
              </RoleButton>
            ))}
          </Space>
        )
      },
    },
  ]

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <PageHeader
        title="人事花名册"
        description="显示司龄与合同剩余天数等常用信息。转正、调动和离职按实际办理结果及日期生效，原记录保留。"
        extra={
          <Space>
            <RoleButton permission="employee:read" icon={<ReloadOutlined />} onClick={() => void load()}>
              刷新
            </RoleButton>
            <RoleButton permission="employee:roster_export" loading={exporting} onClick={exportRoster}>
              导出花名册
            </RoleButton>
            {canDates && <RoleButton type="primary" icon={<UserAddOutlined />} onClick={() => setHireModal(true)}>
              办理入职
            </RoleButton>}
          </Space>
        }
      />

      {lifecycleResult && <Alert data-testid="personnel-lifecycle-result" type="info" showIcon message={lifecycleResult.message}
        description={`保存后员工状态：${STATUS_META[lifecycleResult.status]?.text ?? '待HR核对'}`} />}

      {(!canDates || !canContact) && <Alert type="info" showIcon message="部分个人资料已按角色设置隐藏或部分显示；编辑其他资料时，这些原内容会保留。" />}
      {canDates && <PersonnelEffectsPanel onApplied={load} />}
      {/* 合同预警：HR 最需要先处理的 */}
      {expiring.length > 0 && (
        <Alert
          type={urgentCount > 0 ? 'error' : 'warning'}
          showIcon
          icon={urgentCount > 0 ? <ExclamationCircleOutlined /> : undefined}
          message={
            urgentCount > 0
              ? `${expiring.length} 份合同即将到期，其中 ${urgentCount} 份 7 天内到期`
              : `${expiring.length} 份合同将在 30 天内到期`
          }
          description={
            <Space wrap size={4}>
              {expiring.slice(0, 8).map((c) => {
                const u = contractUrgency(c.days_left)
                return (
                  <Tag key={c.contract_no} color={u.color}>
                    {c.employee_name}：{u.text}
                  </Tag>
                )
              })}
              {expiring.length > 8 && <Text type="secondary">等 {expiring.length} 份</Text>}
            </Space>
          }
        />
      )}

      <Card size="small">
        <Space wrap>
          <Input.Search
            placeholder="搜索工号或姓名"
            allowClear
            value={searchText}
            onChange={event => setSearchText(event.target.value)}
            onSearch={value => { setPage(1); setKeyword(value) }}
            style={{ width: 220 }}
          />
          <Select
            placeholder="全部状态"
            allowClear
            value={status}
            onChange={value => { setPage(1); setStatus(value) }}
            style={{ width: 140 }}
            options={Object.entries(STATUS_META).map(([v, m]) => ({
              value: v, label: m.text,
            }))}
          />
          <Select
            placeholder="全部部门"
            allowClear
            value={departmentId}
            onChange={value => { setPage(1); setDepartmentId(value) }}
            style={{ width: 180 }}
            options={departments.map((d) => ({ value: d.id, label: d.name }))}
          />
          <RoleButton permission="employee:read" onClick={resetFilters}>重置</RoleButton>
        </Space>
      </Card>

      {error !== null && <ErrorState error={error} onRetry={load} />}
      {loading && <LoadingSkeleton rows={6} />}

      {!loading && !error && (
        <Card size="small" title={`共 ${total} 人`}>
          {rows.length === 0 ? (
            <NoResultEmpty
              keyword={activeFilterLabel.trim() || undefined}
              onReset={resetFilters}
            />
          ) : (
            <Table
              size="small"
              rowKey="id"
              dataSource={rows}
              columns={columns}
              pagination={{ current: page, pageSize: 20, total, showSizeChanger: false, onChange: setPage }}
              scroll={{ x: 1200 }}
            />
          )}
        </Card>
      )}

      {/* 员工详情抽屉 */}
      <EmployeeDetailDrawer
        employeeId={detailId}
        identityVisible={identityVisible}
        onClose={() => setDetailId(null)}
        onSaved={load}
      />

      {/* 生命周期操作 */}
      <RoleModal
        title={lifecycleTarget ? `${ACTION_META[lifecycleTarget.action].text}：${lifecycleTarget.row.name}` : ''}
        open={lifecycleTarget !== null && canDates}
        onCancel={() => setLifecycleTarget(null)}
        onOk={() => lifeForm.submit()}
        okText="确认"
        cancelText="取消"
        destroyOnHidden
      >
        {lifecycleTarget && (
          <Space direction="vertical" size={4} style={{ marginBottom: 12 }}>
            <Text type="secondary">
              工号 {lifecycleTarget.row.employee_no} · 当前状态{' '}
              {STATUS_META[lifecycleTarget.row.status]?.text ?? lifecycleTarget.row.status}
            </Text>
            {lifecycleTarget.action === 'resign' && (
              <Alert
                type="warning"
                showIcon
                message={resignationDateNote}
              />
            )}
          </Space>
        )}
        <Form form={lifeForm} layout="vertical" onFinish={submitLifecycle}>
          <Form.Item
            name="effective_date"
            label={lifecycleTarget?.action === 'resign' ? '最后工作日期' : '生效日期'}
            extra={lifecycleTarget?.action === 'resign' ? directResignationNote : lifecycleTarget && ['confirm', 'transfer'].includes(lifecycleTarget.action)
              ? '如需将来生效，请通过转正或调动申请办理。' : undefined}
            rules={[{ required: true, message: lifecycleTarget?.action === 'resign' ? '请选择最后工作日期' : '请选择生效日期' }]}
          >
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          {lifecycleTarget?.action === 'resign' && <Form.Item name="last_pay_date" label="最后计薪日期" preserve={false}
            rules={[{ required: true, message: '请选择最后计薪日期' }]}>
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>}
          {lifecycleTarget?.action === 'transfer' && (
            <>
              <Form.Item name="department_id" label="调入部门">
                <Select
                  allowClear
                  placeholder="不选则保持原部门"
                  options={departments.map((d) => ({ value: d.id, label: d.name }))}
                />
              </Form.Item>
              <Form.Item name="position_id" label="调入岗位">
                <Select
                  allowClear
                  placeholder="不选则保持原岗位"
                  options={positions.map((p) => ({ value: p.id, label: p.name }))}
                />
              </Form.Item>
            </>
          )}
          <Form.Item
            name="reason"
            label="原因说明"
            rules={
              lifecycleTarget?.action === 'resign'
                ? [{ required: true, message: '离职必须填写原因，便于后续查询' }]
                : []
            }
          >
            <Input.TextArea rows={3} maxLength={500} showCount placeholder="将记入员工档案" />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* 入职 */}
      <RoleModal
        title="办理入职"
        open={hireModal && canDates}
        onCancel={() => { if (!hireSaving.current) setHireModal(false) }}
        onOk={() => hireForm.submit()}
        confirmLoading={hireBusy}
        cancelButtonProps={{ disabled: hireBusy }}
        closable={!hireBusy}
        maskClosable={!hireBusy}
        okText="确认入职"
        cancelText="取消"
        destroyOnHidden
      >
        <Form form={hireForm} layout="vertical" initialValues={{ hire_date: defaultHireDate() }} onFinish={submitHire}>
          <Alert
            type="info"
            showIcon
            message="新员工状态为「试用期」，试用期满后可办理转正"
            style={{ marginBottom: 12 }}
          />
          <Form.Item
            name="employee_no"
            label="工号"
            extra="留空时系统自动分配；已有工号可以按原样填写。"
          >
            <Input maxLength={32} placeholder="例如 0007 或 E0007" />
          </Form.Item>
          <Form.Item name="name" label="姓名" rules={[{ required: true, message: '请输入姓名' }]}>
            <Input maxLength={64} />
          </Form.Item>
          {canContact && <Form.Item name="phone" label="手机号">
            <Input maxLength={32} placeholder="选填，存入人事档案" />
          </Form.Item>}
          <Form.Item
            name="hire_date"
            label="入职日期"
            extra="默认为今天，可按实际入职日期修改。"
            rules={[{ required: true, message: '请选择入职日期' }]}
          >
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="department_id" label="部门">
            <Select allowClear options={departments.map((d) => ({ value: d.id, label: d.name }))} />
          </Form.Item>
          <Form.Item name="position_id" label="岗位">
            <Select allowClear options={positions.map((p) => ({ value: p.id, label: p.name }))} />
          </Form.Item>
        </Form>
      </RoleModal>
    </Space>
  )
}
